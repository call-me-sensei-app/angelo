# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab in the running app on Linux, through the Library's own controls, with a signed-in account (live QA, not a suite).

Run on the Fab QA machine (doc/angelo/fab.rst, "Linux") as the person whose Angelo holds the kept Fab sign-in, in an X11
or Wayland session, never through run_native_suites (whose isolated home has no sign-in):

    angelo --factory-startup --enable-event-simulate --python tests/python/angelo_agent/fab_linux_gui_live.py

``FAB_QA_QUERY`` (default "wooden barrel") is searched; only a result Fab shows as already in the account's library is
added (Add to scene on any other also adds it to the library, accepting its license: never done here). The scenario,
a capture at each step: the Library pill in the 3D view; the Fab source; the query and Search, which resumes the kept
sign-in in a managed browser; the results; the item's details and its first version Angelo can add; Add to scene,
which downloads, converts and imports it; the new objects; Undo takes them out and Redo brings them back. The run always
ends with a normal quit, so the verified sign-in is kept for the next run (Disconnect, which purges it, is never pressed).
Writes ``fab-linux-gui.json`` (``success``, ``phase``, ``checks``, ``measurements``) and PNGs to ``ANGELO_QA_DIR``.
"""
import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

import qa_boot  # noqa: E402
import qa_hit  # noqa: E402
import qa_input  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-fab-linux-gui"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "fab-linux-gui.json"
QUERY = os.environ.get("FAB_QA_QUERY", "wooden barrel")
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "measurements": {}, "screenshots": [], "query": QUERY,
         "session": os.environ.get("XDG_SESSION_TYPE") or ("wayland" if os.environ.get("WAYLAND_DISPLAY") else "x11")}
checks, measured = state["checks"], state["measurements"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def region():
    from angelo_agent import library_overlay
    return library_overlay.main_region(view3d())


def overlay():
    from angelo_agent import library_overlay
    return library_overlay.state_for(view3d())


def view():
    from angelo_agent import fab_ui
    return fab_ui.snapshot() or {}


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def centre(rect):
    return qa_hit.point(qa_hit.RAW, region(), rect)


def hit(action, match=lambda value: True):
    """The window point of the drawn control ``action`` whose value ``match`` accepts, or None while none is drawn."""
    for rect, kind, value in overlay().get("hits", ()):
        if kind == action and match(value):
            return centre(rect), value
    return None


def press(action, match=lambda value: True):
    found = hit(action, match)
    if found is None:
        return None
    qa_input.press(window(), lambda: hit(action, match)[0])
    return found[1]


def type_text(text):
    x, y = centre(overlay()["rects"]["pill"])
    for char in text:
        key = 'SPACE' if char == " " else char.upper()
        window().event_simulate(type=key, value='PRESS', x=int(x), y=int(y), unicode=char)
        window().event_simulate(type=key, value='RELEASE', x=int(x), y=int(y))


def key(kind, **modifiers):
    x, y = centre(overlay()["rects"]["pill"]) if overlay().get("rects") else (window().width // 2, window().height // 2)
    window().event_simulate(type=kind, value='PRESS', x=int(x), y=int(y), **modifiers)
    window().event_simulate(type=kind, value='RELEASE', x=int(x), y=int(y), **modifiers)


def wait(phase, condition, limit=60):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        measured[phase + "_s"] = round(time.monotonic() - since, 2)
        return True
    if time.monotonic() - since > limit:
        raise AssertionError("Timed out in %s (Fab status %s, reason %s)" % (
            phase, view().get("status"), view().get("reason_code")))
    return False


def owned_result(value):
    """A result tile for an item Fab shows in the account's library (fab_overlay's tile value is its lookup ticket)."""
    from angelo_agent import fab_ui
    item_id = value[2] if isinstance(value, (tuple, list)) and len(value) == 4 else None
    row = next((r for r in fab_ui.items(view()) if r.get("id") == item_id), None)
    return row is not None and row.get("access") == "owned"


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    current = view()
    state["fab_status_at_end"], state["fab_reason_at_end"] = current.get("status"), current.get("reason_code")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    state["seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_FAB_LINUX_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()   # A normal quit: the verified sign-in is kept (Connection.close_normal_shutdown).


def tick():
    from angelo_agent import fab_ui
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 900, "Run timed out"
        if phase == "boot":
            if not qa_boot.started():
                return .3
            view3d().tag_redraw()
            state["phase"] = "pill"
            return .5
        if phase == "pill":
            if not wait(phase, lambda: (overlay().get("rects") or {}).get("pill") is not None, 30):
                view3d().tag_redraw()
                return .2
            qa_input.press(window(), lambda: centre(overlay()["rects"]["pill"]))
            state["phase"] = "source"
            return .5
        if phase == "source":
            if not wait(phase, lambda: hit("source", lambda v: v == "fab") is not None, 30):
                view3d().tag_redraw()
                return .2
            press("source", lambda v: v == "fab")
            state["phase"] = "query"
            return .5
        if phase == "query":
            if not wait(phase, lambda: overlay().get("source") == "fab", 10):
                return .2
            capture("fab-0-source.png")
            type_text(QUERY)   # Typed once; the click is its own phase, so a slow draw never types it twice.
            state["phase"] = "search"
            return .5
        if phase == "search":
            # A click on Search: only a click's grant may connect or resume the kept sign-in (Enter alone says so).
            if not wait(phase, lambda: overlay().get("query") == QUERY and hit("fab_search") is not None, 10):
                return .2
            state["request_before"] = view().get("request_id")
            state["searched_at"] = time.monotonic()
            press("fab_search", lambda v: True)
            state["phase"] = "results"
            return 1.0
        if phase == "results":
            view3d().tag_redraw()
            current = view()
            if current.get("status") == "sign_in_required":
                raise AssertionError("Fab asks for a sign-in: this machine's kept sign-in is gone (see doc/angelo/fab.rst)")
            if not wait(phase, lambda: current.get("status") == "connected" and bool(fab_ui.items(current))
                        and current.get("query") == QUERY and current.get("search_status") == "ready"
                        and current.get("request_id") != state["request_before"]   # This click's own request.
                        and hit("fab_lookup") is not None, 180):
                return .5
            measured["search_to_results_s"] = round(time.monotonic() - state["searched_at"], 2)
            checks["connected_with_kept_sign_in"] = current.get("status") == "connected"
            state["results"] = [dict(title=r.get("title"), access=r.get("access"), price=r.get("price"))
                                for r in fab_ui.items(current)][:8]
            capture("fab-1-results.png")
            if hit("fab_lookup", owned_result) is None:
                raise AssertionError("No result for %r is in this Fab account's library; nothing was added" % QUERY)
            state["chosen"] = press("fab_lookup", owned_result)
            state["phase"] = "details"
            return 1.0
        if phase == "details":
            view3d().tag_redraw()
            if not wait(phase, lambda: fab_ui.selected(view()) is not None and bool(fab_ui.variants(view())), 120):
                return .5
            item = fab_ui.selected(view())
            state["item"] = dict(title=item.get("title"), access=item.get("access"), license=item.get("license"))
            checks["chosen_item_is_in_the_library"] = item.get("access") == "owned"
            if not checks["chosen_item_is_in_the_library"]:
                raise AssertionError("The details say this item is not in the account's library; nothing was added")
            state["versions"] = [dict(label=v.get("label"), format=v.get("format"), size=v.get("size_bytes"))
                                 for v in fab_ui.variants(view())]
            capture("fab-2-details.png")
            if not view().get("selected_variant_id"):
                if press("fab_select") is None:   # The first version drawn that Angelo can add (only those are live).
                    raise AssertionError("No version of this item can be added")
            state["phase"] = "add"
            return 1.0
        if phase == "add":
            view3d().tag_redraw()
            if not wait(phase, lambda: view().get("selected_variant_id") and hit("fab_add_scene") is not None, 60):
                return .5
            chosen = fab_ui.choice(view(), view().get("selected_variant_id")) or {}
            state["version"] = dict(label=chosen.get("label"), format=chosen.get("format"), size=chosen.get("size_bytes"))
            state["objects_before"] = sorted(o.name for o in bpy.data.objects)
            state["added_at"] = time.monotonic()
            press("fab_add_scene")
            state["phase"] = "imported"
            return 1.0
        if phase == "imported":
            view3d().tag_redraw()
            before = set(state["objects_before"])
            new = lambda: sorted(o.name for o in bpy.data.objects if o.name not in before)  # noqa: E731
            if view().get("reason_code") in ("DOWNLOAD_FAILED", "IMPORT_FAILED", "CACHE_UNAVAILABLE", "DOWNLOAD_LIMIT",
                                             "UNSUPPORTED_FORMAT", "SERVICE_UNAVAILABLE"):
                raise AssertionError("Add to scene ended with " + view()["reason_code"])
            if not wait(phase, lambda: bool(new()) and not fab_ui.working(view()) and not overlay().get("progress"), 900):
                return 1.0
            measured["add_to_imported_s"] = round(time.monotonic() - state["added_at"], 2)
            state["new_objects"] = new()
            checks["asset_added_to_the_scene"] = bool(state["new_objects"])
            checks["added_objects_have_geometry_or_children"] = any(
                bpy.data.objects[name].type in ("MESH", "EMPTY") for name in state["new_objects"])
            capture("fab-3-added.png")
            key('Z', ctrl=True)
            state["phase"] = "undone"
            return 1.0
        if phase == "undone":
            names = set(state["new_objects"])
            if not wait(phase, lambda: not names & {o.name for o in bpy.data.objects}, 20):
                return .3
            checks["one_undo_removes_the_asset"] = True
            capture("fab-4-undone.png")
            key('Z', ctrl=True, shift=True)
            state["phase"] = "redone"
            return 1.0
        if phase == "redone":
            names = set(state["new_objects"])
            if not wait(phase, lambda: names <= {o.name for o in bpy.data.objects}, 20):
                return .3
            checks["redo_brings_it_back"] = True
            capture("fab-5-redone.png")
            state["phase"] = "complete"
            finish()
            return None
        return .5
    except BaseException as error:  # noqa: BLE001  Every failure ends with the report and a normal quit.
        finish(error)
        return None


bpy.app.timers.register(tick, first_interval=1.0)
