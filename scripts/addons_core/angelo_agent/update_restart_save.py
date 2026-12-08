# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Save and Restart reads while its own Save As is up (``update_restart``'s watch): whether the File Browser its
own operator opened is still there, whether a restored document's first Save still asks, and what its confirmed
save does (``saved_as``). Each takes Blender's ``bpy`` (or the restart module) from the caller, so a host test's
stand-in reaches it too."""

import os

OPERATOR = "ANGELO_OT_restart_save_as"   # Operator.bl_idname of the restart's own Save As: the C form.


def own_browsers(bpy, live_windows, token):
    """The areas (pointers) of File Browsers running the restart's own Save As with ``token``. An Asset Browser (also
    a ``FILE_BROWSER`` area) runs no operator; a File Browser another operator opened (Save As, Open, Import) runs that
    one; an earlier restart's runs another token: none of them is this one."""
    return [area.session_uid for _window, area in live_windows.window_areas(bpy.context.window_manager)
            if _runs_own(area, token)]


def _runs_own(area, token):
    if area.type != 'FILE_BROWSER' or getattr(area, "ui_type", None) != 'FILES':
        return False
    operator = getattr(area.spaces.active, "active_operator", None)
    if operator is None or getattr(operator, "bl_idname", "") != OPERATOR:
        return False
    if token is None:   # Any of the restart's.
        return True
    properties = getattr(operator, "properties", None)   # An Operator's own properties (OperatorProperties).
    return getattr(properties, "token", None) == token or getattr(operator, "token", None) == token


def cancel_own_browsers(bpy, live_windows, seen=()):
    """At the add-on's unregister: cancel every File Browser running the restart's own Save As, whatever its token
    (a superseded restart's too), as its Cancel button does; then close any Blender leaves without its operator, the
    class's removal having freed its handler before a queued Save or Cancel arrived (``WM_operator_handlers_clear``).
    ``seen``: the areas the watch saw running its own Save As, which a queued Save or Cancel has already left without
    its operator (in a window or a maximized area); no other File Browser is touched. The records travel with the
    timer, so a reload of this module loses none."""
    def browser(window_uid, area_uid):
        window = live_windows.find(bpy.context.window_manager, live_windows.session(window_uid))
        area = next((candidate for candidate in live_windows.areas(window) if candidate.session_uid == area_uid),
                    None) if window is not None else None
        return window, area

    candidates = [(window.session_uid, area.session_uid)
                  for window, area in live_windows.window_areas(bpy.context.window_manager)
                  if _runs_own(area, None) or (area.session_uid in seen and _left_without_operator(area))]
    records = []
    for window_uid, area_uid in candidates:
        window, area = browser(window_uid, area_uid)
        if area is None:
            continue
        if _runs_own(area, None):
            records.append((window_uid, area_uid))
            with bpy.context.temp_override(window=window, area=area):
                bpy.ops.file.cancel()
        elif area_uid in seen and _left_without_operator(area):
            records.append((window_uid, area_uid))

    def close_left():
        """Close a browser still open without its operator, re-resolving each target after the earlier closes."""
        for target in records:
            match = next(
                ((host, area) for host, area in live_windows.window_areas(bpy.context.window_manager)
                 if (host.session_uid, area.session_uid) == target),
                None,
            )
            if match is None:
                continue
            host, area = match
            if not _left_without_operator(area):
                continue
            if host.screen is not None and host.screen.is_temporary:
                with bpy.context.temp_override(window=host):
                    bpy.ops.wm.window_close()
            else:
                with bpy.context.temp_override(window=host, area=area):
                    bpy.ops.screen.back_to_previous()
        return None
    if records:
        bpy.app.timers.register(close_left, first_interval=0.1, persistent=True)


def _left_without_operator(area):
    """A File Browser (``FILES``: never one switched to Assets) that runs no operator any more."""
    return (area.type == 'FILE_BROWSER' and getattr(area, "ui_type", None) == 'FILES'
            and area.spaces.active.active_operator is None)


def restored_question():
    """Whether the document is a restored one whose first Save over its file still asks (native)."""
    try:
        import _bpy
        return bool(_bpy._angelo_checkpoint.restored_save_pending())
    except (ImportError, AttributeError):
        return False


def saved_as(restart, token, path):
    """The restart's own File Browser confirmed ``path``: save there (asset catalogs with it, ``restart._save_file``);
    the restart goes on only after that save, if its decision still stands and the document is that file. The decision
    stays revocable while Blender saves and runs save_post (a newer decision, a load or the add-on's unregister ends
    it, and then nothing follows). A browser left from a restart that ended meanwhile still saves the file, as the
    person asked, and no restart follows."""
    watch = restart._own_watch(token)
    if watch is None:
        try:
            return restart.bpy.ops.wm.save_as_mainfile(filepath=path, check_existing=False)
        except RuntimeError as error:
            print("Angelo update: saving the file failed:", error)
            return {'CANCELLED'}
    saved = restart._save_file(path)
    if restart._own_watch(token) is not watch:
        return {'FINISHED'} if saved else {'CANCELLED'}   # Revoked during the save: saved, and no restart.
    restart._stop_watching(watch)
    if not saved:
        return {'CANCELLED'}
    if not same_file(restart.bpy.data.filepath, path):   # A save_post callback made another file the document.
        restart._notice(restart.SAVE_FAILED_TITLE, restart.handoff.CHANGED_BODY)
    elif restart._dirty_images():   # Saved before the File Browser opened; nothing may have changed meanwhile.
        restart._notice(restart.SAVE_FAILED_TITLE, restart.IMAGES_FAILED_BODY)
    elif not restart._catalogs_left():
        restart._launch_settled(watch["offer"], watch["ready"], saved=True)
    return {'FINISHED'}


def same_file(a, b):
    """Whether two paths name one file on disk. A file that can't be found (moved by a save_post callback, say) is
    never the saved one: the hand-over would give the installer a path it can't reopen."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False
