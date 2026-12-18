# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-time non-blocking corner notice when a third-party Blender MCP add-on is active.

Shown at most once per detected add-on (persisted via ``third_party_mcp.dismiss``) for unmanaged sessions where
both add-on servers and Angelo's external MCP apps are allowed (and not killed by ``ANGELO_DISABLE_LOCAL_CLI``).
Dismissing or opening Settings records the dismissal so it never nags again across restarts;
**Preferences > AI Providers > External AI apps (MCP)** keeps a quiet status row and one-click switch while any
third-party Blender MCP add-on stays active.

Main thread only (``external_host.pump`` calls ``pump_safely`` outside the listener's own failure boundary;
steady state with no third-party MCP enabled costs one in-memory tuple check and zero filesystem calls).
"""

import sys

from . import third_party_mcp
from .ui_formats import format_list
from .ui_text import iface_, n_

KIND = "third_party_mcp"
PRIORITY = 25   # Below Crash (100), Moved Chats (60), What's New (50); above Update (10).

TITLE_ONE = n_("{addon} may conflict with Angelo")
# app-name: names third-party Blender MCP add-ons (a product category), not the running app
TITLE_MANY = n_("Third-party Blender MCP add-ons detected")
BODY_ONE = n_("{addon} runs raw Python outside Angelo's typed tools, Undo checkpoints, and recovery holds. "
              "Switch to Angelo's built-in MCP server in Settings for safer external AI control.")
BODY_MANY = n_("{addons} run raw Python outside Angelo's typed tools, Undo checkpoints, and recovery holds. "
               "Switch to Angelo's built-in MCP server in Settings for safer external AI control.")
OPEN_SETTINGS = n_("Open Settings")
DISMISS = n_("Dismiss")

shown = None        # (title, body) of the last queued/shown card, for fixtures.
_card = None        # Active or queued corner card.
_shown_modules = () # Tuple of module ids represented by ``_card``.
_failed = False     # Latched after an unexpected error so notice defects never disturb external access.
_state_dir_cache = {"key": None, "path": None}   # Cached state directory so 100ms idle ticks avoid user_resource() I/O.


def text(addons):
    """``(title, body)`` for one or more detected third-party MCP add-ons, translated."""
    if len(addons) == 1:
        addon = addons[0].name
        return iface_(TITLE_ONE, addon=addon), iface_(BODY_ONE, addon=addon)
    labels = third_party_mcp.display_labels(addons)
    names = format_list([labels[item.module] for item in addons])
    return iface_(TITLE_MANY), iface_(BODY_MANY, addons=names)


def _card_class():
    from .update_card import NoticeCard

    class ThirdPartyMcpCard(NoticeCard):
        kind = KIND
        priority = PRIORITY
        retry_when_lost = True   # Survives layout transitions until the person acts on it.

    return ThirdPartyMcpCard


def _redraw_preferences():
    try:
        from . import preferences_ui, providers_page_host
        providers_page_host._model_cache[:] = [0.0, None]
        preferences_ui.redraw()
    except Exception:  # noqa: BLE001 - cosmetic redraw only.
        pass


def _has_card():
    """Whether ``card_host`` currently holds a queued or active card of ``KIND``."""
    host = sys.modules.get(f"{__package__}.card_host")
    if host is None:
        return False
    try:
        return bool(host.queued(KIND) or host.is_active(KIND))
    except Exception:  # noqa: BLE001
        return False


def _withdraw_or_close():
    global _card, _shown_modules
    try:
        host = sys.modules.get(f"{__package__}.card_host")
        if host is not None:
            host.withdraw(KIND)
            if host.is_active(KIND):
                host.close("done")
    except Exception:  # noqa: BLE001 - card_host may not be loaded in pure-host tests.
        pass
    _card = None
    _shown_modules = ()


def sync_after_disable(state_directory=None):
    """Withdraw or close the warning card immediately once no undismissed third-party MCP add-on stays active."""
    if not third_party_mcp.cached_detected():
        if _card is not None or _has_card():
            _withdraw_or_close()
        return
    if state_directory is None:
        try:
            state_directory = _resolve_state_directory(create=False)
        except Exception:  # noqa: BLE001
            state_directory = None
    if not third_party_mcp.unseen_detected(state_directory):
        if _card is not None or _has_card():
            _withdraw_or_close()


def _follow():
    global _card, _shown_modules
    from . import app_notices, card_host
    if card_host.is_active(KIND):
        card_host.check_area()
    # Let app_notices.tick() drain startup notices in strict priority order (Crash > Moved > What's New > here)
    # during the initial STARTUP_DELAY window; once startup has settled, mid-session detections pump immediately.
    if card_host.queued(KIND) and getattr(app_notices, "_whats_new_done", True):
        card_host.pump(app_notices.ready)
    elif not card_host.is_active(KIND) and not card_host.queued(KIND):
        _card = None
        _shown_modules = ()


def _resolve_state_directory(*, create=False):
    """Resolve Angelo's state directory without repeated ``user_resource()`` filesystem checks on idle ticks."""
    from . import state_paths, ui
    override, _variable = state_paths.state_override()
    fn = ui.state_directory
    key = (override, state_paths.session_redirect, fn)
    if not create and _state_dir_cache["key"] == key and _state_dir_cache["path"] is not None:
        return _state_dir_cache["path"]
    try:
        path = fn(create=create)
    except TypeError:
        path = fn()
    path = str(path) if path else ""
    if path or not create:
        _state_dir_cache.update(key=key, path=path)
    return path


def _make_action(state_directory, modules):
    def _act(action, host):
        global _card, _shown_modules
        if action in ("dismiss", "close", "settings"):
            target = state_directory or _resolve_state_directory(create=True)
            third_party_mcp.dismiss(target, modules)
            _card = None
            _shown_modules = ()
        if action == "dismiss":
            host.close("closed")
        elif action == "settings":
            host.close("done")
            from . import providers_page_host
            providers_page_host.open_at("mcp_apps_card")

    return _act


def _preferences_open(bpy):
    """Pure in-memory check for whether any open Blender window currently shows Preferences."""
    try:
        from . import live_windows
        wm = getattr(getattr(bpy, "context", None), "window_manager", None)
        return any(getattr(area, "type", "") == "PREFERENCES" for _win, area in live_windows.window_areas(wm))
    except Exception:  # noqa: BLE001 - restricted context during startup.
        return False


def pump(policy=None, state_directory=None):
    """Refresh cached third-party MCP detection and show the one-time warning card when appropriate (main thread)."""
    global shown, _card, _shown_modules
    bpy = sys.modules.get("bpy")
    if bpy is None:
        return
    before = third_party_mcp.cached_detected()
    after = third_party_mcp.refresh()
    changed = after != before
    ops = sys.modules.get(f"{__package__}.third_party_mcp_ops")
    if ops is not None and getattr(ops, "sync_pending_access", None) is not None:
        ops.sync_pending_access()
    preflight_redraw = ops is not None and getattr(ops, "consume_preflight_redraw", lambda: False)()
    recovered_redraw = ops is not None and getattr(ops, "clear_recovered_errors", lambda: False)()
    if changed or preflight_redraw or recovered_redraw:
        _redraw_preferences()
    # Zero filesystem work on idle ticks when no third-party MCP add-on is active.
    if not after:
        if _card is not None or _has_card():
            _withdraw_or_close()
        return
    if getattr(getattr(bpy, "app", None), "background", False):
        return
    from . import app_notices, external_host, managed_policy
    if app_notices.automation_off():
        return
    if policy is None:
        policy = managed_policy.current()
    # Managed org policy (including ExternalApps=[]) and the local CLI kill switch take precedence: never double-warn
    # when add-on servers are already blocked, and never urge switching when Angelo's external MCP cannot be used.
    no_apps_allowed = policy.external_app_kinds is not None and not policy.external_app_kinds
    if (not policy.allow_add_on_servers or not policy.allow_local_cli_access
            or not policy.allow_external_apps or no_apps_allowed or external_host.kill_switch_reason()):
        if _card is not None or _has_card():
            _withdraw_or_close()
        return
    if ops is not None:
        if changed:
            ops.refresh_auto_connect_later()
        elif _preferences_open(bpy) and getattr(ops, "refresh_auto_connect_if_stale", None) is not None:
            ops.refresh_auto_connect_if_stale()
    if state_directory is None:
        state_directory = _resolve_state_directory(create=False)
    unseen = third_party_mcp.unseen_detected(state_directory)
    if not unseen:
        if _card is not None or _has_card():
            _withdraw_or_close()
        return
    # Do not enter card_host's shared priority queue until startup notices (crash, moved chats, What's New) finish:
    # another consumer (e.g. chat_hint) pumping card_host early must never display this card ahead of crash recovery.
    if not getattr(app_notices, "_whats_new_done", False):
        return
    keys = tuple(third_party_mcp.dismiss_key(item) for item in unseen)
    from . import card_host
    if _card is None or _shown_modules != keys:
        title, body = text(unseen)
        buttons = [("dismiss", iface_(DISMISS), "secondary"), ("settings", iface_(OPEN_SETTINGS), "primary")]
        shown = (title, body)
        _shown_modules = keys
        _card = _card_class()("alert", title, body, buttons=buttons, on_action=_make_action(state_directory, keys))
        card_host.request(_card)
    _follow()


def pump_safely(policy=None, state_directory=None):
    """Isolated main-thread tick: a notice defect never interrupts external app access or policy enforcement."""
    global _failed
    if _failed:
        return
    try:
        pump(policy=policy, state_directory=state_directory)
    except Exception as error:  # noqa: BLE001 - optional notice; never disrupts ExternalHost.
        _failed = True
        print("Angelo: the third-party MCP notice is off after an error:", type(error).__name__, error)


def reset():
    """Clear active card tracking and withdraw any queued/active card (for add-on reload and tests)."""
    global shown, _card, _shown_modules, _failed
    _withdraw_or_close()
    shown = None
    _card = None
    _shown_modules = ()
    _failed = False
    _state_dir_cache.update(key=None, path=None)
