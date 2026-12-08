# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Save and Restart's own Save As in the running app (the maintainer's final audit of 2.2.0, P1-13; the reviews of
7dcf445cc78 and 4418105e54b): an untitled file's Save and Restart opens a real File Browser running the restart's own
operator (``update_restart_save_as``, its token), and only that operator's outcome decides.

Untitled, modified document in the default Director startup; for each case Save and Restart opens the File Browser:
* cancel: its Cancel ends the restart (no watch, no hand-over, no browser left);
* unregister: the add-on's unregister (the restart's, then its operator class removed, as a reload does) leaves no
  File Browser without its operator (Blender frees its handler without ``cancel``, leaving no Save or Cancel), also
  when its Cancel was already pressed and its event still queued;
* another save: a Save Copy while its File Browser is up never hands over; the watch keeps waiting for its own;
* name: a base name changed through Blender's own path (``file.filenum``, which runs the operator's ``check`` as a
  typed name does) shows with its extension: the name Blender's Overwrite warning checks;
* confirm: the same, then its Save writes the very name shown and hands over once.

``launch`` is a recorder: no installer runs and Angelo does not quit. Run through
``run_native_suites.py --gui --include test_blender_update_restart_save_as_gui``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-update-restart-save-as-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
from angelo_agent import product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it.
os.environ["ANGELO_FAKE_CLI_STATE"] = str(OUT / "fake-cli")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "update-restart-save-as-gui.json"
FOLDER = OUT / "documents"
COPY = FOLDER / "copy.blend"
CASES = ["cancel", "unregister", "unregister_queued", "another_save", "name", "confirm"]   # Untitled until the last.
state = {"phase": "boot", "success": False, "checks": {}, "details": {}}
started = time.monotonic()
launched, notices = [], []


def check(name, ok, detail=None):
    state["checks"][name] = bool(ok)
    if detail is not None:
        state["details"][name] = detail


def window():
    return bpy.context.window_manager.windows[0]


def in_view():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return bpy.context.temp_override(window=window(), area=area, region=region)


def restart():
    from angelo_agent import update_restart
    return update_restart


def own_browser():
    """(window, area) of the File Browser running the restart's own Save As with its live watch's token, or None."""
    from angelo_agent import live_windows, update_restart_save
    watch = restart()._watch
    if watch is None:
        return None
    return next(((w, a) for w, a in live_windows.window_areas(bpy.context.window_manager)
                 if update_restart_save._runs_own(a, watch["token"])), None)


def orphan_browsers():
    """File Browsers (not Asset Browsers) left without an operator: no Save or Cancel."""
    from angelo_agent import live_windows
    return [a.as_pointer() for _w, a in live_windows.window_areas(bpy.context.window_manager)
            if a.type == 'FILE_BROWSER' and a.ui_type == 'FILES' and a.spaces.active.active_operator is None]


def in_browser(found):
    win, area = found
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return bpy.context.temp_override(window=win, area=area, region=region)


def modify():
    with in_view():
        bpy.ops.mesh.primitive_cube_add(location=(len(bpy.data.objects) * 2.5, 0, 0))
        bpy.ops.ed.undo_push(message="Add Cube")


def finish(error=None):
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
    else:
        state["phase"] = "complete"
        state["success"] = bool(state["checks"]) and all(state["checks"].values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_UPDATE_RESTART_SAVE_AS", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def install_recorders():
    module = restart()
    module.launch = lambda offer, ready: launched.append({"case": state["case"], "file": bpy.data.filepath})
    module._notice = lambda title, body, *args, **kwargs: notices.append({"case": state["case"], "title": title})


def act(case, found):
    """What the person (or the add-on) does once the restart's own File Browser is up."""
    if case == "cancel":
        with in_browser(found):
            bpy.ops.file.cancel()
    elif case in ("unregister", "unregister_queued"):
        from angelo_agent.update_restart_save_as import ANGELO_OT_restart_save_as
        if case == "unregister_queued":   # Its Cancel pressed: the operator cleared, the event still queued.
            with in_browser(found):
                bpy.ops.file.cancel()
        restart().unregister()
        bpy.utils.unregister_class(ANGELO_OT_restart_save_as)   # As the add-on's full unregister does next.
        state["removed_class"] = ANGELO_OT_restart_save_as
    elif case == "another_save":
        with in_view():
            bpy.ops.wm.save_as_mainfile(filepath=str(COPY), copy=True, check_existing=False)
    else:
        params = found[1].spaces.active.params
        params.directory = str(FOLDER).encode("utf-8")
        params.filename = case   # A base name, as typed.
        with in_browser(found):
            bpy.ops.file.filenum(increment=1)   # Blender changes the name and runs the operator's check.
        state["shown"] = params.filename
        state["found"] = found
        if case == "confirm":
            with in_browser(found):
                bpy.ops.file.execute()


def judge(case):
    mine = [entry for entry in launched if entry["case"] == case]
    if case == "another_save":
        check("another_save_never_hands_over", not mine and COPY.is_file(), mine)
        check("another_save_keeps_waiting_for_its_own", restart()._watch is not None and own_browser() is not None)
        found = own_browser()
        if found is not None:
            with in_browser(found):
                bpy.ops.file.cancel()   # Leave it as the person would.
        return
    if case in ("unregister", "unregister_queued"):
        bpy.utils.register_class(state.pop("removed_class"))   # The add-on comes back, as after a reload.
    check("%s_leaves_no_file_browser_without_its_operator" % case, not orphan_browsers(), orphan_browsers())
    if case == "name":
        shown = state["shown"]
        check("name_shows_its_extension_before_any_save", shown.endswith(".blend") and shown.startswith("name")
              and not (FOLDER / shown).exists() and not mine, {"shown": shown, "launched": mine})
        found = own_browser()
        if found is not None:
            with in_browser(found):
                bpy.ops.file.cancel()
        return
    if case == "confirm":
        written = FOLDER / state["shown"]
        check("confirm_writes_the_name_shown_and_hands_over_once",
              state["shown"].endswith(".blend") and len(mine) == 1 and written.is_file()
              and mine[0]["file"] == str(written), {"shown": state["shown"], "launched": mine})
        check("confirm_ends_the_watch", restart()._watch is None)
        return
    check("%s_ends_the_restart" % case, restart()._watch is None and own_browser() is None and not mine,
          {"watch": restart()._watch is not None, "launched": mine})


def tick():
    try:
        assert time.monotonic() - started < 240, "Save As fixture timed out in " + state["phase"]
        from angelo_agent import director
        phase = state["phase"]
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            FOLDER.mkdir(parents=True, exist_ok=True)
            install_recorders()
            check("starts_untitled", not bpy.data.filepath, bpy.data.filepath)
            state["phase"] = "next"
            return .1
        if phase == "next":
            if not CASES:
                finish()
                return None
            state["case"] = CASES.pop(0)
            modify()
            state["phase"], state["since"] = "dirty", time.monotonic()
            return .1
        case = state["case"]
        if phase == "dirty":
            if not bpy.data.is_dirty:
                assert time.monotonic() - state["since"] < 10, "the edit never marked the file modified"
                return .1
            with in_view():
                restart()._after_prompt("save", SimpleNamespace(), SimpleNamespace())
            state["phase"], state["since"] = "opening", time.monotonic()
            return .1
        if phase == "opening":
            found = own_browser()
            if found is None:
                assert time.monotonic() - state["since"] < 5, case + ": the restart's own File Browser never opened"
                return .1
            if case == "unregister_queued" and not restart()._areas_seen:
                return .1   # As a person's Cancel comes: after the watch's poll has seen its File Browser.
            check("%s_opens_its_own_file_browser" % case, True,
                  {"operator": found[1].spaces.active.active_operator.bl_idname})
            act(case, found)
            state["phase"], state["since"] = "acted", time.monotonic()
            return .1
        if phase == "acted":
            waited = time.monotonic() - state["since"]
            if case == "confirm" and not launched and waited < 8:
                return .1   # The hand-over waits for the saved document to settle.
            if case != "confirm" and waited < 1.5:
                return .1   # Long enough for any hand-over to have begun.
            judge(case)
            state["phase"] = "next"
            return .3
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
