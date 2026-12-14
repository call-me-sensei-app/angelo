# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared Learn/Coach mode bridge and active composer status chip. No bpy at import.

Bridges safely to ``learn_option``'s 3-state API (``OFF`` / ``WATCH`` / ``COACH``) when present, with a standalone
fallback so the UI works both standalone and merged, and safely checks ``learn_viewport_guide`` for active overlays.
When ``COACH`` or ``WATCH`` is active, renders a compact clickable status chip in the composer tray (``composer_chips``)
with stylus-friendly quick actions (Check step, Clear guide, switch mode, turn off) and ``+ > This chat`` overflow.
"""

import sys

from . import canvas_controls, canvas_rtl, learn_option, plus_glyphs, ui_tokens as tk
from .ui_text import iface_, n_

MODE_OFF = getattr(learn_option, "MODE_OFF", "OFF")
MODE_WATCH = getattr(learn_option, "MODE_WATCH", "WATCH")
MODE_COACH = getattr(learn_option, "MODE_COACH", "COACH")
MODES = getattr(learn_option, "MODES", (MODE_OFF, MODE_WATCH, MODE_COACH))

CHIP_COACH = n_("Coach · Step-by-step")
CHIP_COACH_CAPTION = n_("Guided manual steps · Click for options")
CHIP_WATCH = n_("Learn · Cards")
CHIP_WATCH_CAPTION = n_("How-to cards open under steps")
CHECK_STEP = n_("Check step")
CLEAR_GUIDE = n_("Clear guide")
SWITCH_COACH = n_("Coach")
SWITCH_CARDS = n_("Cards")
OPEN_OPTIONS = n_("Learn options")
TURN_OFF = n_("Turn off Learn")
CHECK_PROMPT = n_("I finished this step — please check my work and guide me to the next step.")

TIP_OPEN = n_("Open Learn and Coach options")
TIP_CHECK = n_("Ask Coach to inspect your work on this step")
TIP_CLEAR_GUIDE = n_("Clear the active 3D viewport trace guide")
TIP_OFF = n_("Turn off Learn mode")
TIP_SWITCH_COACH = n_("Switch to step-by-step Coach mode")
TIP_SWITCH_CARDS = n_("Switch to Watch & Learn how-to cards")

# Standalone fallback when sibling branch's learn_option.mode/set_mode is not yet merged: chat_id -> MODE_COACH.
_fallback_modes = {}


def _chat_id(controller):
    state = getattr(controller, "state", None)
    return state.get("id", "") if isinstance(state, dict) else ""


def _loaded_controller(chat_id=""):
    """Return the active controller if ``ui`` is already loaded (never imports ``ui`` or ``bpy``)."""
    ui = sys.modules.get(__package__ + ".ui")
    if ui is None:
        return None
    controller = getattr(ui, "_controller", None)
    if controller is None:
        return None
    if chat_id and _chat_id(controller) != chat_id:
        controllers = getattr(ui, "_controllers", None)
        return controllers.get(chat_id) if isinstance(controllers, dict) else None
    return controller


def _normalize_mode(value):
    return value if value in MODES else MODE_OFF


def current_mode(controller=None, chat_id="", directory=""):
    """Active learning mode (``OFF``, ``WATCH``, or ``COACH``), read from memory only."""
    cid = chat_id or _chat_id(controller)
    mode_fn = getattr(learn_option, "mode", None)
    if callable(mode_fn):
        target = controller if controller is not None else (_loaded_controller(cid) if cid else None)
        if target is not None:
            return _normalize_mode(mode_fn(target))
        if directory:
            mode_for = getattr(learn_option, "_mode_for", None)
            if callable(mode_for):
                return _normalize_mode(mode_for(str(directory), cid))
        return _normalize_mode(mode_fn(cid if cid else None))
    if cid:
        if _fallback_modes.get(cid) == MODE_COACH:
            return MODE_COACH
        on = learn_option.teaching(directory, cid) if directory else learn_option.teaching_now(cid)
        return MODE_WATCH if on else MODE_OFF
    return MODE_OFF


def is_active(controller=None, chat_id="", directory=""):
    return current_mode(controller, chat_id, directory) != MODE_OFF


def is_coaching(controller=None, chat_id="", directory=""):
    return current_mode(controller, chat_id, directory) == MODE_COACH


def guide_active():
    """Whether a 3D viewport trace guide overlay is currently visible (safe optional check)."""
    mod = sys.modules.get(__package__ + ".learn_viewport_guide")
    if mod is None:
        try:
            from . import learn_viewport_guide as mod
        except ImportError:
            return False
    fn = getattr(mod, "active", None)
    try:
        return bool(fn()) if callable(fn) else False
    except Exception:   # noqa: BLE001 - optional viewport guide never breaks chat drawing.
        return False


def clear_viewport_guide():
    """Clear any active 3D viewport trace guide overlay if the module is present."""
    mod = sys.modules.get(__package__ + ".learn_viewport_guide")
    if mod is None:
        try:
            from . import learn_viewport_guide as mod
        except ImportError:
            return False
    fn = getattr(mod, "clear", None)
    if not callable(fn):
        return False
    try:
        fn()
        return True
    except Exception:   # noqa: BLE001 - optional cleanup never blocks turning Learn off.
        return False


def set_mode_for(controller=None, new_mode=MODE_OFF, *, chat_id="", directory="", persist=True):
    """Set the chat's Learn/Coach mode cleanly; clears active trace guides when turning OFF."""
    if new_mode not in MODES:
        raise ValueError(f"Unknown learn mode: {new_mode!r}")
    cid = chat_id or _chat_id(controller)
    target = controller if controller is not None else (_loaded_controller(cid) if cid else None)
    prev = current_mode(target, cid, directory)
    set_fn = getattr(learn_option, "set_mode", None)
    if callable(set_fn):
        arg = target if target is not None else (cid or None)
        try:
            result = _normalize_mode(set_fn(arg, new_mode, persist=persist))
        except TypeError:
            result = _normalize_mode(set_fn(arg, new_mode))
        if new_mode == MODE_OFF and prev != MODE_COACH:
            clear_viewport_guide()
        return result
    if new_mode == MODE_COACH:
        if cid:
            _fallback_modes[cid] = MODE_COACH
            if directory:
                learn_option.set_teaching(directory, cid, False)
        return MODE_COACH
    if cid:
        _fallback_modes.pop(cid, None)
        if directory:
            learn_option.set_teaching(directory, cid, new_mode == MODE_WATCH)
    if new_mode == MODE_OFF:
        clear_viewport_guide()
    return new_mode


def cycle_mode(controller=None, *, chat_id="", directory=""):
    """Cycle ``OFF -> COACH -> WATCH -> OFF``."""
    cid = chat_id or _chat_id(controller)
    target = controller if controller is not None else (_loaded_controller(cid) if cid else None)
    cycle_fn = getattr(learn_option, "cycle", None)
    if callable(cycle_fn):
        result = _normalize_mode(cycle_fn(target))
        if result == MODE_OFF:
            clear_viewport_guide()
        return result
    current = current_mode(target, cid, directory)
    nxt = MODE_COACH if current == MODE_OFF else (MODE_WATCH if current == MODE_COACH else MODE_OFF)
    return set_mode_for(target, nxt, chat_id=cid, directory=directory)


def forget():
    _fallback_modes.clear()


# Composer status chip ----------------------------------------------------------------------------------------------

def chip_shown(controller):
    """Whether the Learn/Coach status chip shows in the composer tray (False when OFF: zero overhead)."""
    return controller is not None and current_mode(controller) != MODE_OFF


def chip_parts(controller):
    """``{"mode", "title", "caption", "buttons": [(label, action, value, tip)], "close_tip"}`` or None."""
    if controller is None:
        return None
    mode = current_mode(controller)
    if mode == MODE_OFF:
        return None
    if mode == MODE_COACH:
        buttons = [(iface_(CHECK_STEP), "learn_chip_check", None, TIP_CHECK)]
        if guide_active():
            buttons.append((iface_(CLEAR_GUIDE), "learn_chip_clear_guide", None, TIP_CLEAR_GUIDE))
        return {"mode": mode, "title": iface_(CHIP_COACH), "caption": iface_(CHIP_COACH_CAPTION),
                "buttons": buttons, "close_tip": TIP_OFF}
    buttons = [(iface_(SWITCH_COACH), "learn_chip_mode", MODE_COACH, TIP_SWITCH_COACH)]
    return {"mode": mode, "title": iface_(CHIP_WATCH), "caption": iface_(CHIP_WATCH_CAPTION),
            "buttons": buttons, "close_tip": TIP_OFF}


def draw_chip(view, state, controller, x, y, width, height=40):
    """Compact/full active Learn/Coach pill in the composer tray; RTL-safe via canvas mirroring."""
    parts = chip_parts(controller)
    if parts is None:
        return
    compact = height < 40
    radius = min(9, height / 2)
    view.shape(x, y, width, height, tk.TEAL, radius)
    if width > 2 and height > 2:
        view.shape(x + 1, y + 1, width - 2, height - 2, tk.TEAL_TINT, max(0, radius - 1))
    if not compact:
        with canvas_rtl.upright(x + 9, plus_glyphs.SMALL) as gx:
            plus_glyphs.small(view, "learn", gx, y + (height - plus_glyphs.SMALL) / 2, tk.TEAL_TINT)
    text_x = x + (8 if compact else 34)
    right = x + width - 30
    pill_h = min(22, height)
    pill_y = y + (height - pill_h) / 2 if compact else y + 9
    for label, action, value, tip in reversed(parts["buttons"]):
        pill = view.measure(label, 11) + 16
        if right - pill - 6 < text_x + 16:   # Narrow chip: keep body hit usable; + > This chat carries the pill.
            continue
        right -= pill + 6
        view.shape(right, pill_y, pill, pill_h, tk.TEAL_SOFT, pill_h / 2)
        text_y = pill_y + (max(2, (pill_h - 11) / 2 + 1) if compact else 7)
        view.text(label, right + 8, text_y, 11, tk.TEAL)
        state["hits"].append(((right, pill_y, pill, pill_h), action, value))
        canvas_controls.label(state, action, value, iface_(tip))
    text_w = max(8, right - text_x - 6)
    if compact:
        view.text(view.elide(parts["title"], text_w, 12), text_x, y + height / 2 - 4, 12)
    else:
        view.text(view.elide(parts["title"], text_w, 12), text_x, y + 23, 12)
        view.text(view.elide(parts["caption"], text_w, 10.5), text_x, y + 8, 10.5, tk.TEAL)
    close_h = min(height, 27)
    close_y = y + height - close_h
    view.icon("close", x + width - 12, close_y + close_h / 2 if compact else y + 20)
    state["hits"].append(((x + width - 26, close_y, 26, close_h), "learn_chip_off", None))
    canvas_controls.label(state, "learn_chip_off", None, iface_(parts["close_tip"]))
    if right > x:
        state["hits"].append(((x, y, right - x, height), "learn_chip_open", None))
        canvas_controls.label(state, "learn_chip_open", None, iface_(TIP_OPEN))


def _redraw_all(context):
    try:
        from . import live_windows
        for window in live_windows.windows(context.window_manager):
            for area in live_windows.areas(window):
                area.tag_redraw()
    except Exception:   # noqa: BLE001 - best-effort redraw when headless.
        if getattr(context, "area", None) is not None:
            context.area.tag_redraw()


def dispatch(context, controller, state, action, value):
    """Handle clicks on the active Learn/Coach composer status chip."""
    from . import learn_ui
    cid = _chat_id(controller)
    directory = learn_ui._directory()
    if action == "learn_chip_open":
        import bpy
        bpy.ops.angelo.learn('INVOKE_DEFAULT')
        return True
    if action == "learn_chip_mode" and value in MODES:
        set_mode_for(controller, value, chat_id=cid, directory=directory)
        _redraw_all(context)
        return True
    if action == "learn_chip_cycle":
        cycle_mode(controller, chat_id=cid, directory=directory)
        _redraw_all(context)
        return True
    if action == "learn_chip_off":
        set_mode_for(controller, MODE_OFF, chat_id=cid, directory=directory)
        _redraw_all(context)
        return True
    if action == "learn_chip_clear_guide":
        clear_viewport_guide()
        _redraw_all(context)
        return True
    if action == "learn_chip_check":
        from . import console
        from .display_text import error_notice
        try:
            if hasattr(controller, "require_model_chat"):
                controller.require_model_chat()
            console.send_message(controller, iface_(CHECK_PROMPT), run_chosen_tools=False)
        except Exception as error:   # noqa: BLE001 - report refusal cleanly in the chat transcript.
            controller.emit("message", {"role": "error", **error_notice(error)})
            return False
        _redraw_all(context)
        return True
    return False
