# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The AI Providers page's open ⋯ menu as an input owner (split from ``providers_page_host``: 500-line rule).

A drawn overlay takes every interaction inside its rectangle and is the only thing C registers beneath it (2.2.0
final audit, overlay click-through: the menu took left clicks only, so Tab focused a page control behind it and
Return or Space acted on it, and the wheel and a right press reached the page). While the menu is open:

* **Keys** are the menu's alone: Tab and Shift+Tab, Up and Down move its own focus (its controls, wrapping); Return
  or Space act on the control the keyboard focused, exactly as a click does; Escape closes it. Any other key goes
  nowhere (never to the page's routing behind it). C is told the menu's focus, not the page's
  (``providers_page_actions.register``), so a key's ticket is minted for the menu's control alone.
* **Pointer**: every press, release, wheel or gesture inside the menu is its own; a left click on one of its controls
  runs it. A press of any button outside closes the menu and goes no further (a click-away). The wheel outside it
  still scrolls the page, which moves the menu with its button.
"""

from . import card_kit as kit
from . import providers_page_layout
from .input_policy import refresh_move

BUTTONS = frozenset({'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE', 'BUTTON4MOUSE', 'BUTTON5MOUSE', 'BUTTON6MOUSE',
                     'BUTTON7MOUSE'})
SCROLLS = frozenset({'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'WHEELINMOUSE', 'WHEELOUTMOUSE', 'TRACKPADPAN',
                     'TRACKPADZOOM', 'MOUSEROTATE', 'MOUSESMARTZOOM'})
POINTER = BUTTONS | SCROLLS | frozenset({'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'})
ACTIVATE = frozenset({'RET', 'NUMPAD_ENTER', 'SPACE'})
STEPS = {'TAB': 1, 'DOWN_ARROW': 1, 'UP_ARROW': -1}
RUNNING = {'RUNNING_MODAL'}


def event(menu, event, window, area, x, y, act, close):
    """One event while ``menu`` (``providers_page_host._menu``: its ``ui`` and laid-out ``plan``) is open, at region
    point (x, y): the modal's return set, or None for what stays the page's (moving the pointer off the menu, the
    wheel outside it). ``act(action, value)`` runs a control as its click does; ``close()`` closes the menu."""
    ui, plan = menu["ui"], menu["plan"]
    target = kit.hit_test(plan, x, y)
    inside = target is not None or kit.over(plan, x, y)   # The card, and any popover of it past its edge.
    kind, value = event.type, event.value
    if kind in ('MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'):
        if target != ui.hover:
            ui.hover = target
            area.tag_redraw()
        if inside:
            window.cursor_set('HAND' if target else 'DEFAULT')
            return {'PASS_THROUGH'} if refresh_move(event) else RUNNING   # A quit waits for a refresh (as a sheet).
        return None
    if kind in BUTTONS:
        if value in ('PRESS', 'DOUBLE_CLICK'):   # A fast second click is a press too (as flow_menu reads it).
            from . import grant_focus
            grant_focus.forget(window, "providers")
            ui.pressed = target if kind == 'LEFTMOUSE' and providers_page_layout.press_lands(ui, x, y) else None
            menu["keyboard"] = False
            if not inside:
                close()
        elif value == 'RELEASE' and kind == 'LEFTMOUSE':
            pressed, ui.pressed = ui.pressed, None
            if pressed is not None and pressed == target:
                act(pressed[0], pressed[1])
        area.tag_redraw()
        return RUNNING
    if kind in SCROLLS:   # Inside, the menu's own (a menu taller than the region scrolls: card_kit.turn).
        if inside and plan.scroll and kit.turn(plan, ui, event, x, y):
            from . import grant_focus
            grant_focus.forget(window, "providers")
            area.tag_redraw()
        return RUNNING if inside else None
    if kind in POINTER or kind.startswith("NDOF_"):
        return None
    if value != 'PRESS':   # A key's release (or an input method's event): the menu's, nothing to do.
        return RUNNING
    order = plan.focus_order
    if kind == 'ESC':
        close()
    elif kind in STEPS and order:
        from . import canvas_focus, grant_focus
        step = -STEPS[kind] if kind == 'TAB' and event.shift else STEPS[kind]
        ring = ("page." + ui.focus[0], ui.focus[1]) if menu.get("keyboard") and ui.focus in order else None
        if kind != 'TAB':
            grant_focus.forget(window, "providers")   # An arrow: a Tab hint's promise is spent.
        if kind != 'TAB' or not canvas_focus.take_tab(window, "providers", ring):   # The person's Tab (C's focus),
            kit.tab_step(plan, ui, step < 0)   # by place as every kit host steps; or the Tab hint's control, kept.
        menu["keyboard"] = True
    elif kind in ACTIVATE and not getattr(event, "is_repeat", False) and menu.get("keyboard") and ui.focus in order:
        from . import grant_hints   # A focus C no longer holds (Cmd-Tab, an agent's run): the hint, never a refusal.
        grant_hints.key_answer(window, "providers", "page." + ui.focus[0], ui.focus[1], act, ui.focus[0], ui.focus[1])
    area.tag_redraw()
    return RUNNING
