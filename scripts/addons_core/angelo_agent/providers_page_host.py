# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hosts the AI Providers page on Angelo's canvas inside the Preferences content region (drawing via POST_PIXEL,
View2D scrolling, one modal per Preferences window; open ⋯ menu or connection sheet takes region events first)."""

import time
import bpy
from bpy.app.handlers import persistent
from bpy.types import Operator
from .ui_text import iface_
from .input_policy import modal_options, overlay_passes, refresh_move
from . import canvas_focus, canvas_rtl, card_kit as kit, card_tips, preferences_ui, providers_page_draw, providers_page_layout, providers_page_model
from . import grant_focus, grant_guard, grant_hints, live_windows, providers_page_actions, providers_page_external, providers_page_rail, ui_tokens
from . import card_host_input, card_list_input, providers_menu_input, scissor_rect
from .providers_page_jump import follow as _follow_jump, open_at  # noqa: F401  open_at: a notice's way to the policy.

_handler = _view = None
_plans, _ui, _keyboard, _modals = {}, {}, set(), set()   # region number -> (plan, height)/UiState/ring; modal windows.
SPACER_UNIT = 20  # UI_UNIT_Y at a UI scale of 1
states_drawn = []  # Page model summaries drawn, newest last (bounded): fixtures assert on them.
_menu = _sheet = None   # Open ⋯ menu (providers_menu) and connection sheet (providers_sheet.ConnectionSheet).
_sheet_ui, _sheet_plan, _sheet_keyboard = kit.UiState(), None, False   # Last-drawn sheet view; per-region below.
_sheet_regions = {}   # region session number -> {"plan": Plan, "ui": UiState, "keyboard": bool}.


class _SheetHost:
    """What the sheet's ``act`` may do (the same calls as ``card_host.Host``)."""
    def __init__(self, card): self.card = card
    def redraw(self): preferences_ui.redraw()
    def close(self, how="done"): close_sheet(how, self.card)
    def after(self, seconds, function):
        card = self.card
        bpy.app.timers.register(lambda: function() if _sheet is card else None, first_interval=seconds)


def open_sheet(card):
    """Show ``card`` (a ``providers_sheet.ConnectionSheet``) over the page; it replaces an open one."""
    global _sheet, _sheet_plan, _sheet_keyboard, _sheet_ui
    close_sheet("replaced")
    grant_focus.forget(None, "providers")
    _sheet_regions.clear()
    _sheet, _sheet_plan, _sheet_keyboard, _sheet_ui = card, None, False, kit.UiState()   # Unscrolled, nothing focused.
    _open_menu(None)   # A sheet closes the ⋯ menu, and C's mark that the person opened it (review of bbbb8729d75, NIT-3).
    card.opened(_SheetHost(card))
    preferences_ui.redraw()
    if not bpy.app.timers.is_registered(_watch_sheet):
        bpy.app.timers.register(_watch_sheet, first_interval=1.0)


def _watch_sheet():
    """Close the sheet (wiping its key) once no Preferences window shows the page: a closed window never says so."""
    if _sheet is None:
        return None
    if not (preferences_ui.is_selected() and any(a.type == 'PREFERENCES' for _w, a in live_windows.window_areas(bpy.context.window_manager))):
        return close_sheet("lost")
    return 1.0


def close_sheet(how="done", card=None):
    global _sheet, _sheet_plan, _sheet_keyboard
    if _sheet is None or (card is not None and _sheet is not card):
        return
    closing, _sheet, _sheet_plan, _sheet_keyboard = _sheet, None, None, False
    _sheet_regions.clear()
    grant_focus.forget(None, "providers")
    closing.closed(how)
    preferences_ui.redraw()


def _sheet_state(area, region=None):
    return providers_page_actions.sheet_region(area, region, _sheet_regions, _sheet_plan, _sheet_ui, _sheet_keyboard)


def _set_sheet_keyboard(slot, on):
    global _sheet_keyboard
    if slot is not None:
        slot["keyboard"] = on
    _sheet_keyboard = on


def _canvas_view():
    global _view
    if _view is None:
        from .card_host import _View
        _view = _View()
    return _view


def draw_panel(layout, context):
    """The section's panel body: True when the canvas page draws it (an interactive Preferences window)."""
    if bpy.app.background or not isinstance(layout, bpy.types.UILayout) or (region := context.region) is None:
        return False
    ensure_handler()
    scale = context.preferences.system.ui_scale
    height = built[0].card[3] if (built := _plan(context, region, 0.0)) else 1200   # Spacer matches height in same redraw.
    column = layout.column()
    column.scale_y = max(1.0, height / (SPACER_UNIT * scale))
    column.label(text="")
    if (window := context.window) is not None and (pointer := window.session_uid) not in _modals:
        bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(pointer), _start_input), first_interval=0)
    return True


def ensure_handler():
    global _handler
    if _handler is None:
        _handler = bpy.types.SpacePreferences.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL')


def _top(region):
    return region.view2d.view_to_region(0, 0, clip=False)[1]


def _draw():
    with scissor_rect.host(), ui_tokens.themed():
        _draw_themed()


def _draw_themed():
    global _sheet_plan, _sheet_ui
    context, region = bpy.context, bpy.context.region
    if region is None or not preferences_ui.is_selected():
        return
    pointer = region.session_uid
    state = _ui.setdefault(pointer, kit.UiState())
    state.time = time.monotonic()
    if pointer not in _keyboard:
        state.focus = None
    if (built := _plan(context, region, _top(region), state)) is None:
        return
    plan, model = built
    _plans[pointer] = (plan, plan.card[3])
    _follow_jump(region, plan)   # A pending jump to a section (the managed notice's lock, a notice's button).
    _remember(model)
    view = _canvas_view()
    menu = _menu_plan(context, region, plan, view)
    sheet = sheet_ui = None
    if _sheet is not None:
        slot = _sheet_regions.setdefault(pointer, {"ui": kit.UiState(), "keyboard": False})
        sheet_ui = slot["ui"]
        sheet_ui.time, sheet_ui.focus = state.time, sheet_ui.focus if slot["keyboard"] else None
        sheet = slot["plan"] = _sheet_plan = _sheet.layout(view, region.width, region.height, context.preferences.system.ui_scale, sheet_ui)
        _sheet_ui = sheet_ui
    providers_page_actions.register(context.window, region, plan, menu, sheet,   # C's focus: the open overlay's.
                                    sheet_ui if sheet else (_menu["ui"] if menu is not None else state))
    canvas_rtl.begin(region.width)
    try:
        providers_page_draw.draw(view, plan, region.width, region.height, state.time)
        from . import card_draw, card_tips
        for overlay in (menu, sheet):   # The open ⋯ menu, then a connection sheet over everything.
            if overlay is not None:
                card_draw.draw(view, overlay)
        card_tips.draw(view, sheet or plan, sheet_ui if sheet else state, region.width, region.height)
    finally:
        canvas_rtl.end()
    __import__("gpu").state.blend_set('NONE')
    if (getattr(plan, "animated", False) or (_sheet is not None and _sheet.animated)) and not bpy.app.timers.is_registered(_animate):
        bpy.app.timers.register(_animate, first_interval=0.08)


def _menu_plan(context, region, plan, view):
    """Lay out the open ⋯ menu under its button (closed when its connection or button is gone)."""
    global _menu
    if _menu is None:
        return None
    _menu, built = providers_page_actions.menu_plan(_menu, context, region, plan, view)
    return built


def _animate():
    """One more frame for a spinning chip (only while one spins; never while the page is hidden)."""
    if preferences_ui.is_selected() and (any(getattr(plan, "animated", False) for plan, _ in _plans.values())
                                         or (_sheet is not None and _sheet.animated)):
        preferences_ui.redraw()
    return None


_model_cache = [0.0, None]   # (when, model): the panel's spacer and the canvas share one build per redraw.


def _plan(context, region, top, state=None):
    """``(plan, model)`` for the region with the page's top edge at ``top``; None while the add-on is half-registered."""
    return providers_page_actions.page_plan(_model_cache, _canvas_view, context, region, top, state)


def _remember(model):
    summary = providers_page_model.summary(model)
    if not states_drawn or states_drawn[-1] != summary:
        states_drawn.append(summary)
        del states_drawn[:-16]


def _start_input(window):
    area = next((a for a in live_windows.areas(window) if a.type == 'PREFERENCES'), None) if window else None
    if (region := next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None) is None or window.session_uid in _modals:
        return None
    try:
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.angelo.providers_page_input('INVOKE_DEFAULT')
    except RuntimeError:
        pass   # A timer: None (returned) ends it.


from .providers_page_actions import MENU_OPERATORS, SIMPLE_OPERATORS  # noqa: E402  (split: 500-line rule)


def _open_menu(record_id):
    global _menu
    _menu = providers_page_actions.next_menu(_menu, record_id, getattr(bpy.context, "window", None))
    preferences_ui.redraw()


def plan_for(region):
    return _plans.get(region.session_uid, (None, 0))[0]


def act(action, value, window, area, region):
    """One page action, in the grant scope of the person's press on it when it minted a ticket (grant_guard)."""
    grant_guard.ticketed("page.", action, value, _act, action, value, window, area, region)


def _act(action, value, window, area, region):
    """Run one page action through the existing operators (with the Preferences region as context)."""
    from . import ui
    ops, prefs = bpy.ops.angelo, ui.preferences()
    with bpy.context.temp_override(window=window, area=area, region=region):
        from .providers_sheet import ConnectionSheet
        if action == "add":
            open_sheet(ConnectionSheet(group=value[0], provider=value[1]) if isinstance(value, tuple) else ConnectionSheet(group=value or providers_page_model.CODING))
        elif action == "edit":
            _open_menu(None)
            if ui.connections().records.get(value):
                open_sheet(ConnectionSheet(connection_id=value))
        elif action == "menu":
            _open_menu(value)
            if _menu:   # Opened by the person (in their press's or key's grant scope only): its keys' focus is theirs,
                grant_guard.opened(window, "providers")   # as the Flows menu's and the chat's popovers' (C refuses else).
        elif action == "menu_close":
            _open_menu(None)
        elif action == "menu_remove" and _menu:   # Not once its menu has closed (a quick second click): nothing.
            _menu["confirm"] = True
        elif action == "menu_remove_confirm" and _menu:
            record_id = _menu["id"]
            _open_menu(None)
            ops.connection_remove('EXEC_DEFAULT', connection_id=record_id)
        elif action in MENU_OPERATORS:
            _open_menu(None)
            name, prop = MENU_OPERATORS[action]
            getattr(ops, name)('EXEC_DEFAULT', **{prop: value})
        elif action == "reconnect":
            ops.connection_signin('INVOKE_DEFAULT', connection_id=value)
        elif action == "connect_opencode":
            ops.connect_opencode('INVOKE_DEFAULT')
        elif action == "quick_connect":
            providers_page_actions.run_quick_connect(ops, value)
        elif action == "quick_connect_cancel":
            ops.quick_connect_cancel('EXEC_DEFAULT', mode=value[0], flow_token=value[1])
        elif action == "dismiss_suggestion":
            ops.dismiss_native_suggestion('EXEC_DEFAULT', mode=value)
        elif action in SIMPLE_OPERATORS:   # Team sign-in and AI Enhance: the operators the stock page called.
            name, how, prop = SIMPLE_OPERATORS[action]
            getattr(ops, name)(how, **({prop: value} if prop else {}))
        elif action in providers_page_external.ACTIONS:   # External AI apps (external_ui).
            providers_page_external.act(ops, action, value)
        elif action in providers_page_rail.ACTIONS:   # Where the Sessions panel stands, and every 3D view redrawn.
            providers_page_rail.act(action, value)
        elif action in providers_page_actions.OWN:   # Enable the add-on; Always allow scripts' limits link.
            providers_page_actions.act_own(action)
        elif action in ("toggle", "pref") and prefs is not None:   # A switch, or a choice: (preference, its value).
            name, new = (value, not getattr(prefs, value)) if action == "toggle" else value
            setattr(prefs, name, new)
            bpy.context.preferences.is_dirty = True
    _model_cache[:] = [0.0, None]
    preferences_ui.redraw()


class ANGELO_OT_providers_page_input(Operator):
    bl_idname = "angelo.providers_page_input"
    bl_label = "AI Providers Page"
    bl_description = "Pointer and keyboard input for the AI Providers page in Preferences"
    bl_options = {'INTERNAL'} | modal_options(bl_idname)   # Auto-save never waits for it (input_policy).

    def invoke(self, context, event):
        if (window := context.window) is None or window.session_uid in _modals:
            return {'CANCELLED'}
        self.window = window.session_uid
        _modals.add(self.window)
        context.window_manager.modal_handler_add(self)
        providers_page_model.show_art(window)
        return {'RUNNING_MODAL'}

    def cancel(self, _context):   # Its window closed (Preferences): Blender calls this, not modal. Returns nothing.
        _modals.discard(self.window)
        # ``self.window`` is a session number; grant_focus keys windows by address, so it takes the live window.
        # Once that window is gone, every window's promise on this surface goes (only Preferences shows it).
        grant_focus.forget(live_windows.find(bpy.context.window_manager, live_windows.session(self.window),
                                             live=False), "providers")
        providers_page_model.hide_art()

    def _finish(self):
        return self.cancel(None) or {'FINISHED', 'PASS_THROUGH'}   # cancel returns nothing.

    def modal(self, context, event):
        try:
            if (window := context.window) is None or window.session_uid != self.window:
                return {'PASS_THROUGH'}
            if overlay_passes(event, context.window_manager):   # Timers, window events and the quit key.
                return {'PASS_THROUGH'}
            area, region = providers_page_actions.target_region(window, event.mouse_x, event.mouse_y)
            if area is None or not preferences_ui.is_selected():
                return self._finish()
            if (plan := plan_for(region) if region else None) is None:
                return {'PASS_THROUGH'}
            state = _ui.setdefault(region.session_uid, kit.UiState())
            over = region.x <= event.mouse_x < region.x + region.width and region.y <= event.mouse_y < region.y + region.height
            if not over:
                state.pointer = None
                sheet_ui = _sheet_state(area, region)[3]
                sheet_ui.pressed = _sheet_ui.pressed = None   # Outside page: sheet press ends too.
                sheet_ui.pressed_select = _sheet_ui.pressed_select = None
                if state.hover or state.pressed or getattr(state, "refused", False) or getattr(state, "hover_hit", None) is not None:
                    state.hover = state.pressed = state.refused = state.hover_hit = None
                    area.tag_redraw()
                return {'PASS_THROUGH'}
            x, y = canvas_rtl.pointer_x(event.mouse_x - region.x, region.width), event.mouse_y - region.y
            if (_sheet is not None or (_menu or {}).get("plan") is not None) and event.type == 'LEFTMOUSE':
                state.refused = False   # The sheet or a drawn ⋯ menu takes this gesture: no page refusal outlives it.
            if _sheet is not None:
                return self._sheet_event(event, window, area, x, y, region)
            if _menu is not None and _menu.get("plan") is not None:
                used = self._menu_event(event, window, area, region, x, y)
                if used is not None:
                    return used
            hit = kit.hit_test(plan, x, y, raw=True)
            target = (hit[1], hit[2]) if hit is not None else None
            if event.type == 'MOUSEMOVE':
                state.pointer = (x, y)
                new_hover = card_tips.hover_key(plan, state, target, hit=hit)
                if new_hover != ((state.hover, getattr(state, "hover_hit", None)) if state.hover is not None else None):
                    state.hover = target
                    state.hover_hit = new_hover[1] if new_hover is not None else None
                    window.cursor_set('HAND' if target else 'DEFAULT')
                    area.tag_redraw()
                return {'PASS_THROUGH'}
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                state.pressed, state.refused = (target, False) if providers_page_layout.press_lands(state, x, y, target) else (None, target is not None)
                _keyboard.discard(region.session_uid)
                grant_focus.forget(window, "providers")
                area.tag_redraw()
                return {'RUNNING_MODAL'} if target else {'PASS_THROUGH'}
            if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                pressed, state.pressed, refused, state.refused = state.pressed, None, getattr(state, "refused", False), False
                area.tag_redraw()
                if pressed is not None and pressed == target:
                    window.cursor_set('DEFAULT')
                    act(target[0], target[1], window, area, region)
                    return {'RUNNING_MODAL'}
                return {'RUNNING_MODAL'} if pressed or refused else {'PASS_THROUGH'}
            if event.value == 'PRESS' and event.type == 'TAB' and plan.focus_order:
                ring = ("page." + state.focus[0], state.focus[1]) if state.focus in plan.focus_order else None
                if not canvas_focus.take_tab(window, "providers", ring):   # Else the Tab hint's control, taken back.
                    kit.tab_step(plan, state, event.shift)   # By place: a control may be listed twice.
                _keyboard.add(region.session_uid)
                return area.tag_redraw() or {'RUNNING_MODAL'}
            if event.value == 'PRESS' and event.type in {'RET', 'NUMPAD_ENTER', 'SPACE'} and region.session_uid in _keyboard \
                    and state.focus in plan.focus_order and not event.is_repeat:   # A held key acts once.
                grant_hints.key_answer(window, "providers", "page." + state.focus[0], state.focus[1], act, *state.focus,
                                       window, area, region)
                return {'RUNNING_MODAL'}
            if event.value == 'PRESS' and event.type == 'ESC' and region.session_uid in _keyboard:
                _keyboard.discard(region.session_uid)
                state.focus = None
                return area.tag_redraw() or {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        except RuntimeError as error:   # A cancelled or refused operator never kills the Preferences modal handler.
            grant_guard.said_refusal(error) or print("Angelo: AI Providers action failed:", error)
            return {'PASS_THROUGH'}

    def _menu_event(self, event, window, area, region, x, y):
        """The open ⋯ menu owns every key and every press inside it (``providers_menu_input``); None: the page's."""
        return providers_menu_input.event(_menu, event, window, area, x, y,
                                          lambda action, value: act(action, value, window, area, region),
                                          lambda: _open_menu(None))

    def _sheet_event(self, event, window, area, x, y, region=None):
        """A modal sheet owns the page region: pointer, keys and wheel (taller than the region, it scrolls: ``kit.turn``)."""
        region, slot, plan, ui, _sheet_keyboard = _sheet_state(area, region)
        card, host = _sheet, _SheetHost(_sheet)
        if plan is None:
            return {'RUNNING_MODAL'}
        hit = kit.hit_test(plan, x, y, raw=True)
        target = (hit[1], hit[2]) if hit is not None else None
        if event.type == 'MOUSEMOVE':
            ui.pointer = (x, y)
            muted = getattr(ui, "list_hover_muted", None)
            if muted is not None and (x, y) != muted:
                ui.list_hover_muted = muted = None
            if not (muted is not None and getattr(plan, "open_select", None)):
                if card_list_input.moved(plan, ui, target, event):   # The lit row follows real motion, drawn at once.
                    area.tag_redraw()
                if (nh := card_tips.hover_key(plan, ui, target, hit=hit)) != ((ui.hover, getattr(ui, "hover_hit", None)) if ui.hover is not None else None):
                    ui.hover = target
                    ui.hover_hit = nh[1] if nh is not None else None
                    window.cursor_set('HAND' if target else 'DEFAULT')
                    area.tag_redraw()
            return {'PASS_THROUGH'} if refresh_move(event) else {'RUNNING_MODAL'}   # A quit waits for a refresh.
        if kit.turn(plan, ui, event, x, y):   # A wheel turn or trackpad pan: a sheet scrolled to fit.
            grant_focus.forget(window, "providers")
            return area.tag_redraw() or {'RUNNING_MODAL'}
        def _sheet_key_act(action, value):
            grant_hints.key_answer(window, "providers", "sheet." + action, value, grant_guard.ticketed,
                                   "sheet.", action, value, card.act, action, value, host)
        def _pop_act(action, value):
            _sheet_key_act(action, value)
            kit.invalidate_popover(plan, ui, action=action, value=value, close=_sheet_key_act)
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            card_list_input.pressed(plan, ui, target, lambda: card_host_input.end_editing(card))
            ui.pressed, ui.focus = target if card.lands(x, y) else None, None   # connect_settle
            ui.pressed_select = getattr(hit, "select_key", None) if ui.pressed is not None else None
            _set_sheet_keyboard(slot, False)
            grant_focus.forget(window, "providers")
            if target is None and kit.has_live_popover(plan, ui) and not any(kit.inside(c, x, y) for c in plan.covers):
                kit.dismiss_popover(plan, ui, _pop_act)
            return area.tag_redraw() or {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            pressed, p_sel = ui.pressed, getattr(ui, "pressed_select", None)
            ui.pressed = ui.pressed_select = None
            card_list_input.pressed(plan, ui)
            if pressed is not None and pressed == target and (p_sel is None or getattr(hit, "select_key", None) == p_sel):
                if pressed[0] in card_list_input.DISMISSALS and kit.has_live_popover(plan, ui):
                    kit.dismiss_popover(plan, ui, _pop_act)
                else:
                    grant_guard.ticketed("sheet.", pressed[0], pressed[1], card.act, pressed[0], pressed[1], host)
                    kit.invalidate_popover(plan, ui, action=pressed[0], value=pressed[1], close=_sheet_key_act)
            return area.tag_redraw() or {'RUNNING_MODAL'}
        if card_list_input.popover_route(event, plan, ui, card, _pop_act, card_host_input.end_editing):
            if event.type not in {'RET', 'NUMPAD_ENTER', 'SPACE'}:
                grant_focus.forget(window, "providers")
            return area.tag_redraw() or {'RUNNING_MODAL'}
        if event.value != 'PRESS':
            return {'RUNNING_MODAL'}
        focus, editing = providers_page_actions.sheet_focus(card, ui, plan), providers_page_actions.sheet_editing(card)
        kf = focus if editing and focus[0] and event.type in {'RET', 'NUMPAD_ENTER'} else ("", None)
        if editing and event.type not in canvas_focus.MODIFIERS | {'TAB'} and grant_hints.key_answer(
                window, "providers", "sheet." + kf[0], kf[1], providers_page_actions.sheet_key,
                *kf, card, event, host, hint=None if kf[0] in ("", "field") else "tab"):
            card_list_input.changed(plan, ui, True)   # The sheet took the key: its drawn lists are stale (card_key).
            if event.type in {'ESC', 'TAB'}:
                ui.popover_swallow = event.type
            if event.type not in {'RET', 'NUMPAD_ENTER'}:
                grant_focus.forget(window, "providers")
            return area.tag_redraw() or {'RUNNING_MODAL'}
        order = plan.focus_order
        if event.type == 'TAB' and order:
            providers_page_actions.sheet_tab(window, plan, ui, card, _sheet_keyboard, focus, event.shift)
            _set_sheet_keyboard(slot, True)
        elif event.type in {'RET', 'NUMPAD_ENTER', 'SPACE'} and not getattr(event, "is_repeat", False):
            focused = ui.focus if _sheet_keyboard and ui.focus in order else None
            if focused and not any((action, value) == focused for _rect, action, value in plan.hits):
                ui.followed = None
            elif focused:
                if focused[0] in card_list_input.DISMISSALS and kit.has_live_popover(plan, ui):
                    kit.dismiss_popover(plan, ui, _pop_act)
                else:
                    _sheet_key_act(focused[0], focused[1])
                    kit.invalidate_popover(plan, ui, action=focused[0], value=focused[1], close=_sheet_key_act)
            elif event.type != 'SPACE' and not (_sheet_keyboard and ui.focus) and not getattr(plan, "covers", None) \
                    and card.default_action in plan.hit_actions():
                providers_page_actions.sheet_default(window, area, plan, card, host, region=region)
        elif event.type == 'ESC':
            grant_guard.ticketed("sheet.", card.cancel_action, None, card.act, card.cancel_action, None, host)
        elif event.type not in canvas_focus.MODIFIERS:
            grant_focus.forget(window, "providers")
        return area.tag_redraw() or {'RUNNING_MODAL'}


@persistent
def _load_pre(*_args):
    close_sheet("lost")   # The typed key never outlives the file it was typed over.


def register():
    bpy.utils.register_class(ANGELO_OT_providers_page_input)
    bpy.app.handlers.load_pre.append(_load_pre)


def unregister():
    global _handler, _view
    close_sheet("lost")
    if bpy.app.timers.is_registered(_watch_sheet):
        bpy.app.timers.unregister(_watch_sheet)
    if _load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_load_pre)
    if _handler is not None:
        bpy.types.SpacePreferences.draw_handler_remove(_handler, 'WINDOW')
        _handler = None
    for state in (_plans, _ui, _modals, _sheet_regions):
        state.clear()
    _view = None
    bpy.utils.unregister_class(ANGELO_OT_providers_page_input)
