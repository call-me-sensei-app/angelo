# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The add-on's app handlers keep working after File > Open, the first open and the second (test_native_app_handlers
reads every registration; this runs the ones an open used to drop, in Blender).

Blender removes non-persistent app handlers when a file opens, and a non-persistent ``load_pre`` fires for the first
open only. Each handler is registered here as its module registers it, then a file is opened twice; after each open:
* Flow's load reset (``flow_host._load_pre``) ran: the scene captures and the flow cache of the file before are gone
  (a run or a cache left pointing into the old file is what the reset prevents);
* Flow's scene-change count (``flow_capture._scene_updated``) moves when the scene is edited, so a Scene Capture is
  taken again rather than reused.
* AI Motion's sweep (``motion_workspace._deferred_sweep``) ran at the load: the file was saved with a leftover work
  scene (as a crash or quit leaves one), and the sweep the load scheduled removes it;
* a Save and Restart whose Save As is up when another window opens a file (``update_restart``'s watch, set up as its
  ``_after_prompt`` does) ends at that load: Blender's "save modified asset catalogs" is as it was and none of the
  watch's handlers stay.
Then, on a third open, a Restart to Update whose helper is already running (a stand-in installer process and native
layer, the add-on's own launch): its change handler and poll outlive the load, and once the helper is ready the poll
refuses the changed document before any native quit request, closes the helper's stdin, reaps that exact process,
clears "restarting" and detaches its watchers.
Last, the add-on's unregister (a reload, or Blender's quit) while Restart to Update waits ends its Save As watch and
its settle with every handler they added, the persistent ones included: none of theirs is left, before a fourth open
or after it, and the catalog setting is back (the maintainer's final audit of 2.2.0, P1-13).
(The bake check's render count and the UV checker card's stale mark are scoped to their owners, which a file open
ends; test_native_app_handlers lists why.)

No provider, account, network or GPU. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
import traceback
from pathlib import Path

import bpy

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
from angelo_agent import flow_capture, flow_host, motion_workspace, update_restart  # noqa: E402

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, passed, **observed):
    report["checks"][name] = bool(passed)
    if observed:
        report["observed"][name] = observed


def register_as_the_modules_do():
    flow_capture.register()   # depsgraph_update_post: _scene_updated
    bpy.app.handlers.load_pre.append(flow_host._load_pre)   # As flow_host.register (without its nodes and timer).
    motion_workspace.register()   # undo_post, redo_post, load_post: _deferred_sweep


def leave_a_work_scene():
    """A work scene of AI Motion's in the file, as a crash or quit during a job saves one."""
    scene = bpy.data.scenes.new("Motion Work")
    scene[motion_workspace.MARK] = True


def watch_a_save_as():
    """Save and Restart's watch on an untitled file's Save As, as update_restart._after_prompt sets it up (the File
    Browser itself is not opened: a background Blender has no window)."""
    native = update_restart._native_jobs()
    before = native.catalogs_save_with_file()
    if hasattr(update_restart, "_watch_document"):   # The watch as one phase (the 2.2.0 final audit, P1-13).
        update_restart._watch_document(None, None)
        return native, before
    update_restart._watch = {"offer": None, "ready": None, "saved_path": None, "failed": False,
                             "opened": time.monotonic(), "asking": False,
                             "catalogs": update_restart._catalogs_with_file(True)}
    pairs = getattr(update_restart, "_watch_handlers", None)   # Before the fix: its two save handlers alone.
    for handler, list_ in (pairs() if pairs else ((update_restart._on_saved, bpy.app.handlers.save_post),
                                                  (update_restart._on_save_failed, bpy.app.handlers.save_post_fail))):
        list_.append(handler)
    bpy.app.timers.register(update_restart._watch_save, first_interval=0.5)
    return native, before


def edit_the_scene():
    cube = bpy.data.objects.get("Cube") or bpy.data.objects.new("Cube", bpy.data.meshes.new("Cube"))
    if cube.name not in bpy.context.scene.collection.objects:
        bpy.context.scene.collection.objects.link(cube)
    cube.location.x += 0.25
    bpy.context.view_layer.update()


def after_open(which, path):
    flow_capture._captures[("Flow", "Capture")] = (flow_capture._scene_changes, 0.0)   # The file before's.
    flow_host._cache["Flow"] = {"definition": None}
    native, catalogs_before = watch_a_save_as()
    opened = bpy.ops.wm.open_mainfile(filepath=path) == {'FINISHED'}
    check("%s_open_finished" % which, opened)
    watching = [h.__name__ for name in ("save_post", "save_post_fail", "load_post")
                for h in getattr(bpy.app.handlers, name) if getattr(h, "__module__", "") == update_restart.__name__]
    check("%s_open_ends_the_save_and_restart_watch" % which,
          update_restart._watch is None and native.catalogs_save_with_file() == catalogs_before and not watching,
          watch=update_restart._watch is not None, catalogs=native.catalogs_save_with_file(), before=catalogs_before,
          handlers=watching)
    leftovers = [s.name for s in bpy.data.scenes if s.get(motion_workspace.MARK)]
    scheduled = bpy.app.timers.is_registered(motion_workspace._sweep_timer)
    if scheduled:
        bpy.app.timers.unregister(motion_workspace._sweep_timer)
        motion_workspace._sweep_now()   # What the timer runs (a background Blender runs no timers).
    check("%s_open_sweeps_ai_motions_leftover_work_scene" % which,
          leftovers and scheduled and not any(s.get(motion_workspace.MARK) for s in bpy.data.scenes),
          leftovers=leftovers, scheduled=scheduled, after=[s.name for s in bpy.data.scenes])
    check("%s_open_ran_flows_load_reset" % which, not flow_capture._captures and "Flow" not in flow_host._cache,
          captures=list(flow_capture._captures), cache=list(flow_host._cache))
    registered = {
        "flow_capture._scene_updated": flow_capture._scene_updated in bpy.app.handlers.depsgraph_update_post,
        "flow_host._load_pre": flow_host._load_pre in bpy.app.handlers.load_pre,
        "motion_workspace._deferred_sweep": motion_workspace._deferred_sweep in bpy.app.handlers.load_post}
    check("%s_open_keeps_every_handler" % which, all(registered.values()), registered=registered)
    before = flow_capture._scene_changes
    edit_the_scene()
    check("%s_open_still_counts_scene_edits" % which, flow_capture._scene_changes > before,
          before=before, after=flow_capture._scene_changes)


def installer_across_a_load(path):
    import subprocess
    from types import SimpleNamespace
    from angelo_agent import update_restart_handoff
    process = subprocess.Popen([sys.executable, "-c", "import sys, time; sys.stdin.read(); time.sleep(600)"],
                               stdin=subprocess.PIPE)
    states, restarting, not_started, ready_now = {}, [], [], [False]

    def request(fd, invocation, generation):
        owner = object()
        states[owner] = "PENDING"
        return owner
    native = SimpleNamespace(_update_quit_protocol=lambda: 2, _update_quit_catalog_generation=lambda: 17,
                             _update_quit_request=request, _update_quit_revoke=lambda owner: states.update(
                                 {owner: "REVOKED"}) or True,
                             _update_quit_status=lambda owner: {"schema": 1, "phase": states[owner],
                                                                "channel_closed": states[owner] == "REVOKED"})
    live = SimpleNamespace(set_restarting=restarting.append, target=lambda offer: "next",
                           preparer=lambda: SimpleNamespace(still_valid=lambda ready: True))
    ready = SimpleNamespace(family="linux", work=str(OUT / "update-work"), version="9.9.9",
                            install_root=str(Path(bpy.app.binary_path).parent), payload="", fingerprint="",
                            gatekeeper="0")   # The running app's folder: Linux's relaunch path needs it (no writes).
    restart = update_restart
    saved = {name: getattr(restart, name) for name in ("_quit_native", "_ready_module", "_not_started", "card_host")}
    install_saved = {name: getattr(restart.update_install, name) for name in ("start", "ready")}
    recovery_saved = restart.update_card.linux_recovery
    try:
        restart._quit_native, restart._ready_module = (lambda: native), (lambda: live)
        restart._not_started = lambda target: not_started.append(traceback.format_exc()[-400:])   # Why, when raised.
        restart.card_host = SimpleNamespace(is_active=lambda kind: True, request=lambda card: None)
        restart.update_install.start = lambda request_: process
        restart.update_install.ready = lambda work, invocation: ready_now[0]
        restart.update_card.linux_recovery = lambda root, version: ("", "", "")
        restart.launch(SimpleNamespace(download=None), ready)
        record = restart._installer
        launched = record is not None and record["process"] is process and restarting == ["9.9.9"]
        restart._poll_installer()   # Not ready yet: it waits.
        opened = bpy.ops.wm.open_mainfile(filepath=path) == {'FINISHED'}
        kept = {"poll": bpy.app.timers.is_registered(restart._poll_installer),
                "change_handler": restart._installer_document_changed in bpy.app.handlers.load_pre,
                "changed": bool(record and record["changed"])}
        ready_now[0] = True
        for _ in range(50):   # The poll's passes (a background Blender runs no timers): refuse, then drain.
            if restart._poll_installer() is None:
                break
            time.sleep(0.1)
        watchers = [name for name in update_restart_handoff.CHANGE_KINDS
                    if restart._installer_document_changed in getattr(bpy.app.handlers, name)]
        refused = len(not_started) == 1 and "Work changed while preparing restart" in not_started[0]
        check("an_installer_running_at_a_file_open_is_refused_its_stdin_closed_and_reaped",
              launched and opened and all(kept.values()) and refused and not states and restart._installer is None
              and process.poll() is not None and process.stdin.closed and restarting[-1:] == [None] and not watchers,
              launched=launched, opened=opened, kept=kept, refused=refused, native_requests=len(states),
              installer=restart._installer is not None, exited=process.poll(), stdin_closed=process.stdin.closed,
              restarting=restarting, watchers=watchers, told=not_started)
    finally:
        for timer in (restart._poll_installer, motion_workspace._sweep_timer):   # This open's pending ones.
            if bpy.app.timers.is_registered(timer):
                bpy.app.timers.unregister(timer)
        for name, value in saved.items():
            setattr(restart, name, value)
        for name, value in install_saved.items():
            setattr(restart.update_install, name, value)
        restart.update_card.linux_recovery = recovery_saved
        if process.poll() is None:
            process.kill()
            process.wait()


def unregister_while_waiting(path):
    from angelo_agent import update_ready, update_restart_handoff
    mine = ("angelo_agent.update_restart", "angelo_agent.update_restart_handoff")

    def left():   # The restart's watch and settle handlers (a started installer's own is not one of them).
        return [getattr(h, "__qualname__", repr(h)) for name in ("save_post", "save_post_fail", "load_post", "load_pre",
                                                                 "save_pre", "undo_pre", "redo_pre",
                                                                 "depsgraph_update_post")
                for h in getattr(bpy.app.handlers, name)
                if getattr(h, "__module__", "") in mine and h is not update_restart._installer_document_changed]
    native, catalogs_before = watch_a_save_as()
    watching = left()
    update_ready.unregister()
    check("unregister_ends_the_save_as_watch",
          watching and not left() and update_restart._watch is None
          and native.catalogs_save_with_file() == catalogs_before and not bpy.app.timers.is_registered(
              update_restart._watch_save), watching=watching, left=left(), watch=update_restart._watch is not None,
          catalogs=native.catalogs_save_with_file(), before=catalogs_before)
    update_ready.register()
    update_restart._launch_settled(None, None, saved=False)   # The settle before a hand-over (no timer runs here).
    settling = left()
    update_ready.unregister()
    ended = left()
    opened = bpy.ops.wm.open_mainfile(filepath=path) == {'FINISHED'}
    check("unregister_ends_the_settle_and_nothing_of_it_outlives_an_open",
          len(settling) == len(update_restart_handoff.CHANGE_KINDS) and not ended and opened and not left(),
          settling=settling, ended=ended, opened=opened, after_open=left())
    update_ready.register()


try:
    register_as_the_modules_do()
    edit_the_scene()
    leave_a_work_scene()
    path = str(OUT / "app_handlers.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    after_open("first", path)
    after_open("second", path)   # A non-persistent load_pre fires for the first open only.
    installer_across_a_load(path)
    unregister_while_waiting(path)
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("APP HANDLERS failed checks:", json.dumps(failed))
print("APP HANDLERS observed:", json.dumps(report["observed"], default=str)[:4000])
assert report["success"], failed or report.get("error")
