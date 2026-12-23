# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The AI Providers page's operator tables and its controls as C's consent regions (split from
``providers_page_host``: 500-line rule).

Every control the page, its open ⋯ menu or a connection sheet draws is a consent region (``grant_guard``,
doc/angelo/grant_operators.rst "Authority in C"); a click on one runs in the grant scope of its press's ticket. An
open menu or sheet registers only its own controls: the page beneath takes no press while one is open.
"""

from . import fab_ui, grant_focus, grant_guard, providers_page_endpoints, providers_page_personal
from .ui_text import is_rtl

SIMPLE_OPERATORS = {"team_sign_in": ("team_sign_in", 'INVOKE_DEFAULT', None), "team_sign_out": ("team_sign_out", 'INVOKE_DEFAULT', None),
                    "team_cancel": ("team_cancel_sign_in", 'EXEC_DEFAULT', None), "team_refresh": ("team_refresh", 'EXEC_DEFAULT', None),
                    "team_copy_link": ("team_copy_sign_in_link", 'EXEC_DEFAULT', None), **providers_page_endpoints.OPERATORS, **providers_page_personal.OPERATORS,
                    "team_console": ("team_open_console", 'EXEC_DEFAULT', "page"), "enhancer": ("enhancer_settings", 'INVOKE_DEFAULT', None), **fab_ui.PREF_OPERATORS,
                    "forget_agent_changes": ("forget_agent_changes", 'INVOKE_DEFAULT', None),
                    "choose_default_project_folder": ("choose_default_project_folder", 'INVOKE_DEFAULT', None),
                    "clear_default_project_folder": ("clear_default_project_folder", 'EXEC_DEFAULT', None),
                    "choose_project_folder": ("choose_project_folder", 'INVOKE_DEFAULT', None),
                    "clear_project_folder": ("clear_project_folder", 'EXEC_DEFAULT', None),
                    "configure_compute_server": ("server_offload_config", 'INVOKE_DEFAULT', None),
                    "probe_compute_server": ("server_offload_probe", 'EXEC_DEFAULT', None),
                    "connect_acp_harness": ("connect_acp_harness", 'INVOKE_DEFAULT', "mode")}   # Folder browsers, server & ACP CLIs.
MENU_OPERATORS = {"menu_cancel_signin": ("cancel_signin", "mode"), "menu_reconnect": ("connection_signin", "connection_id"),
                  "menu_load_key": ("connection_load_key", "connection_id"), "menu_check": ("connection_check", "connection_id")}


def register(window, region, plan, menu, sheet, ui=None):
    """The controls drawn now in ``region``: the sheet's if one is open, else the menu's if open, else the page's; and
    the one a key acts on (``ui``'s focus; in a sheet, else the field being typed in: ``sheet_focus``)."""
    if window is None:
        return
    focus = getattr(ui, "focus", None)
    if sheet is not None:
        from . import providers_page_host
        focus = (sheet_focus(providers_page_host._sheet, ui, sheet)
                 if getattr(sheet, "open_select", None) or getattr(sheet, "covers", None)
                 else sheet_focus(providers_page_host._sheet, ui))
    surface, prefix, hits = ("providers", "page.", getattr(plan, "hits", None) or [])
    if sheet is not None:
        prefix, hits = "sheet.", getattr(sheet, "hits", None) or []
    elif menu is not None:
        hits = getattr(menu, "hits", None) or []
    grant_focus.keep_visible(window, surface, hits, prefix, region=region)
    grant_guard.canvas_regions(window, region, surface, hits, 1.0, is_rtl(), prefix=prefix, focus=focus,
                               popover=menu is not None and sheet is None)   # The ⋯ menu, opened by the person,
    # closes with it; a sheet over the page is never that popover (Claude reviews of 72ebe387242, SHOULD-1, and of
    # bbbb8729d75, NIT-3: C would take a sheet's code-moved focus for the person's).


def sheet_focus(sheet, ui, plan=None):
    """``(action, value)`` of the sheet's control a key acts on, as C's focus: an open dropdown's choice first, else
    its keyboard focus, else the field the person is typing in (never while a cover is open); ``("", None)``."""
    sel = getattr(plan, "open_select", None) if plan is not None else None
    if sel is not None:
        chosen = sel.get("highlighted") if sel.get("highlighted") is not None else sel.get("selected")
        return (sel["option_action"], chosen) if chosen is not None else (sel["open_action"], sel["open_value"])
    if ui.focus:
        return ui.focus
    if plan is not None and getattr(plan, "covers", None):
        return ("", None)
    fields = sheet._fields() if sheet is not None and hasattr(sheet, "_fields") else {}
    editing = next((name for name, field in fields.items() if getattr(field, "editing", False)), None)
    return ("field", editing) if editing else ("", None)


def sheet_editing(sheet):
    """Whether any text field of ``sheet`` is being typed in (so ``sheet.key_event`` owns its keys)."""
    from . import card_host_input
    return card_host_input.editing(sheet)


def end_sheet_editing(sheet):
    """End text editing in every field of ``sheet`` (e.g. when Tab moves keyboard focus onto a control)."""
    from . import card_host_input
    return card_host_input.end_editing(sheet)


def sheet_key(action, value, card, event, host):
    """Run ``card.key_event`` in the grant scope of a field's Return ticket (``providers_page_host._sheet_event``)."""
    return grant_guard.ticketed("sheet.", action, value, card.key_event, event, host)


from .providers_page_jump import JUMPS
OWN = ("enable", "script_limits") + tuple(JUMPS)   # The page's actions that run no operator of Angelo's.


def act_own(action):
    """Enable the add-on, or open the published limits of agent scripts (Always allow scripts' link): only that
    address, never one a page action carries (script_access.LIMITS_URL)."""
    import bpy
    if action == "enable":
        bpy.ops.preferences.addon_enable(module="angelo_agent")
    elif action in JUMPS:   # The managed notice's lock: to the section it locks.
        from . import providers_page_jump
        providers_page_jump.request(JUMPS[action])
    elif action == "script_limits":
        from . import script_access
        bpy.ops.wm.url_open(url=script_access.LIMITS_URL)


def run_quick_connect(ops, mode):
    """Run ``angelo.quick_connect`` and record synchronous operator failures inline so Preferences never looks dead."""
    from . import quick_connect
    try:
        ops.quick_connect('EXEC_DEFAULT', mode=mode)
    except RuntimeError as error:
        if grant_guard.said_refusal(error):
            return
        quick_connect.record_failure(mode, str(error)[:200])


def next_menu(menu, record_id, window):
    """The ⋯ menu after the person's press for ``record_id`` (None: close): a new one, or None when it closes or the
    same record's is pressed again. A closing menu takes C's mark that it was theirs with it (``close_menu``)."""
    opened = {"id": record_id, "confirm": False} if record_id and not (menu and menu["id"] == record_id) else None
    if menu is not None and opened is None:
        close_menu(window)
    return opened


def close_menu(window):
    """The person's ⋯ menu closed: C's mark that the "providers" surface is a popover they opened goes at once (a sheet
    that replaces the menu shares the surface; Claude review of 72ebe387242, SHOULD-1)."""
    from . import grant_authority, grant_focus
    if not grant_guard.script_running():
        grant_focus.forget(window, "providers")
    close = getattr(grant_authority.GUARD, "close_surface", None) if grant_authority.available() else None
    if window is not None and close is not None and not grant_guard.script_running():
        try:
            close(window.as_pointer(), "providers")
        except (PermissionError, ValueError, TypeError) as error:
            print("Angelo: the providers menu's surface was not closed:", error)


def default_ring(card, plan):
    """``(idname, value)`` of the sheet's default button as C rings it, or None when it is not drawn."""
    hit = next((h for h in getattr(plan, "hits", None) or [] if h[1] == card.default_action), None)
    return None if hit is None else ("sheet." + hit[1], hit[2])


def target_region(window, x, y):
    """The Preferences ``(area, region)`` under ``(x, y)`` in ``window``, else its first Preferences area."""
    from . import live_windows
    areas = [a for a in live_windows.areas(window) if a.type == 'PREFERENCES']
    if not areas:
        return None, None
    for area in areas:
        region = next((r for r in area.regions if r.type == 'WINDOW'), None)
        if region is not None and region.x <= x < region.x + region.width and region.y <= y < region.y + region.height:
            return area, region
    first = areas[0]
    return first, next((r for r in first.regions if r.type == 'WINDOW'), None)


def sheet_region(area, region, regions, fallback_plan, fallback_ui, fallback_keyboard):
    """``(region, slot, plan, ui, keyboard)`` for ``area``/``region`` from ``regions`` (region number -> slot),
    falling back to single-sheet globals only when no region has drawn the open sheet yet."""
    region = region or next((r for r in getattr(area, "regions", ()) if r.type == 'WINDOW'), None)
    slot = regions.get(region.session_uid) if region is not None else None
    if slot is not None:
        return region, slot, slot.get("plan"), slot["ui"], slot["keyboard"]
    return region, None, (None if regions else fallback_plan), fallback_ui, (False if regions else fallback_keyboard)


def sheet_default(window, area, plan, card, host, region=None):
    """Return with nothing focused on a sheet: its default action through ``grant_hints.answer_at`` (Claude review of
    bbbb8729d75, NIT-2), so the sheet's own checks still speak (an empty key says so and takes the caret there), and a
    grant it reaches refuses quietly while its button says Tab reaches it, which the sheet's next Tab then does
    (``default_ring``). Never "Only your own click…"; ``ConnectionSheet.grants`` still guards ``card_host``."""
    from . import grant_focus, grant_hints
    grant_focus.forget(window, "providers")
    region = region or next((r for r in getattr(area, "regions", ()) if r.type == 'WINDOW'), None)
    ring = default_ring(card, plan)
    if region is None or ring is None:
        return
    x, y, width, height = next(h[0] for h in plan.hits if h[1] == card.default_action)
    left = region.x + (region.width - (x + width) if is_rtl() else x)
    grant_hints.answer_at((window.session_uid, left, region.y + y, width, height, "tab"), grant_guard.ticketed,
                          "sheet.", "", None, card.act, card.default_action, None, host,
                          _promise=(window, "providers") + ring)


def menu_plan(menu, context, region, plan, view):
    """Lay out the open ⋯ menu under its button; returns ``(menu_or_None, plan_or_None)``."""
    from . import card_kit as kit, providers_menu, saved_keys_ui, ui
    from .ui_text import iface_
    record = ui.connections().records.get(menu["id"])
    if record is None or (anchor := next((r for r, a, v in plan.hits if a == "menu" and v == menu["id"]), None)) is None:
        return None, None
    confirm = (record["name"], iface_(saved_keys_ui.TEXT.remove_description)) if menu["confirm"] else None
    if not menu.get("keyboard"):   # Its ring only while the keyboard moves in it (providers_menu_input).
        menu.setdefault("ui", kit.UiState()).focus = None
    menu["plan"] = providers_menu.layout(view, anchor, providers_menu.items(ui, record), confirm,
                                         (region.width, region.height), context.preferences.system.ui_scale,
                                         menu.setdefault("ui", kit.UiState()))
    return menu, menu["plan"]


def page_plan(cache, canvas_view, context, region, top, state=None):
    """``(plan, model)`` for the region with the page's top edge at ``top``; None while the add-on is half-registered."""
    import time
    from . import card_kit as kit, providers_page_layout, providers_page_model, ui
    now = time.monotonic()
    model = cache[1] if now - cache[0] < 0.05 else None
    if model is None:
        try:
            model = providers_page_model.build(ui, ui.preferences())
        except Exception:   # Enable/disable in progress: draw nothing this frame.
            import traceback
            traceback.print_exc()
            return None
        cache[:] = [now, model]
    return providers_page_layout.layout(canvas_view(), model, region.width, top,
                                        context.preferences.system.ui_scale, state or kit.UiState()), model


def sheet_tab(window, plan, ui, card, keyboard, focus, shift):
    """Move or retake keyboard focus on Tab in an open connection sheet."""
    from . import canvas_focus, card_kit as kit
    ring = ("sheet." + ui.focus[0], ui.focus[1]) if keyboard and ui.focus in plan.focus_order else None
    ring = ring or (None if focus[0] else default_ring(card, plan))   # Or the default's.
    end_sheet_editing(card)
    if canvas_focus.take_tab(window, "providers", ring):   # The Tab hint's control, taken back in place.
        ui.focus, ui.focus_at, ui.focus_k = (ring[0][len("sheet."):], ring[1]), None, None
    else:   # A field typed in has no ring: its Tab moves on.
        kit.tab_step(plan, ui, shift)
