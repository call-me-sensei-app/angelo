# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fallback routing when ``ui.request_chat_dock`` refuses a dock for workspace geometry.

Tries the opposite side in the active workspace first, then untried ``Layout*`` workspaces
with a 3D Viewport (preferring the originally requested side first). Restores the original
workspace and original refusal when no layout fits. Draft, cursor, font and callbacks stay intact.
"""

import bpy

from . import live_windows

_DOCK_RETRY_MESSAGES = (
    "Not enough space beside Properties for a separate chat column",
    "Angelo could not create the outer chat column",
    "Align the adjacent editor column before moving chat",
)


def is_room_error(error):
    """Whether a failed dock was refused for its geometry (not a closed window or changed draft)."""
    return isinstance(error, ValueError) or str(error).startswith(_DOCK_RETRY_MESSAGES)


def final_error(fallback, error, retry):
    """Preserve the original workspace refusal when geometry retries are exhausted."""
    return fallback.get("origin_error", error) if retry and is_room_error(error) and isinstance(fallback, dict) else error


def _restore_origin(window, fallback):
    if window is None or not isinstance(fallback, dict):
        return
    origin_name = fallback.get("origin", "")
    if not origin_name:
        return
    from . import director
    origin = bpy.data.workspaces.get(origin_name)
    if origin is not None and origin != window.workspace and not director.is_director_workspace(origin):
        try:
            window.workspace = origin
        except Exception:   # noqa: BLE001 - best-effort restore on final failure
            pass


def _layout_dock_workspace(window, tried):
    """First untried ``Layout*`` workspace with a 3D Viewport, else None."""
    from . import director, studio_workspaces
    current_uid = window.workspace.session_uid if window.workspace is not None else None
    for workspace in bpy.data.workspaces:
        if workspace.session_uid == current_uid or not workspace.name.startswith("Layout"):
            continue
        if director.is_director_workspace(workspace) or studio_workspaces.tab_kind(workspace) is not None:
            continue
        if not any((workspace.session_uid, edge) not in tried for edge in ("LEFT", "RIGHT")):
            continue
        if any(area.type == "VIEW_3D" for screen in workspace.screens for area in live_windows.screen_areas(screen)):
            return workspace
    return None


def _schedule_retry(window_pointer, side, fallback, draft_override, on_complete, on_error, failed, *, after=None):
    """Schedule the next fallback dock once its window (and optional switched workspace) is ready."""
    from . import ui
    from .input_policy import layout_blocking

    waiting = [0]

    def step(target):
        if target is None:   # The live_windows.deferred wait gave up, or the window closed.
            ui._layout_timer = None
            failed(RuntimeError("The target Angelo window closed while chat was moving"), False)  # i18n: English detail inside the stored Chat layout notice
            return None
        if after is not None and (target.workspace is None or target.workspace.session_uid != after):
            waiting[0] += 1
            if waiting[0] <= 40:   # Let Blender apply the workspace switch on the event loop.
                return 0.05
            ui._layout_timer = None
            _restore_origin(target, fallback)
            failed(RuntimeError("The workspace changed before the chat could open"), False)  # i18n: English detail inside the stored Chat layout notice
            return None
        if layout_blocking(target):
            return 0.1
        ui._layout_timer = None
        try:
            ui.request_chat_dock(target, side, draft_override=draft_override, on_complete=on_complete,
                                 on_error=on_error, _fallback=fallback)
        except Exception as error:   # noqa: BLE001 - a fallback must not escape its timer
            _restore_origin(target, fallback)
            failed(error, False)
        return None

    ui._layout_timer = live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_pointer),
                                             step, settle=True)
    bpy.app.timers.register(ui._layout_timer, first_interval=0.05)
    return True


def retry(error, window_pointer, side, fallback, draft_override, on_complete, on_error, failed):
    """Other side in this workspace first, then an untried Layout workspace. True when scheduled."""
    window = live_windows.find(bpy.context.window_manager, live_windows.session(window_pointer), live=False)
    if not is_room_error(error):
        _restore_origin(window, fallback)
        return False
    fallback.setdefault("origin_error", error)
    if window is None or window.workspace is None:
        return False
    tried = fallback.setdefault("tried", set())
    uid = window.workspace.session_uid
    tried.add((uid, side))
    other = "LEFT" if side == "RIGHT" else "RIGHT"
    if (uid, other) not in tried:
        return _schedule_retry(window_pointer, other, fallback, draft_override, on_complete, on_error, failed)
    workspace = _layout_dock_workspace(window, tried)
    if workspace is None:
        _restore_origin(window, fallback)
        return False
    preferred = fallback.get("side", side)
    next_side = preferred if (workspace.session_uid, preferred) not in tried else ("LEFT" if preferred == "RIGHT" else "RIGHT")
    try:
        window.workspace = workspace
    except Exception:   # noqa: BLE001 - a workspace cannot be switched: report the original dock error
        _restore_origin(window, fallback)
        return False
    return _schedule_retry(window_pointer, next_side, fallback, draft_override, on_complete, on_error, failed,
                           after=workspace.session_uid)
