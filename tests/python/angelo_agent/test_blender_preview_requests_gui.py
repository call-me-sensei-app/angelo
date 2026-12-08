# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Icon preview requests that code they run frees or restarts, in the running app (review r35 on c1c7555916a).

Started with ``--threads 1``: the depsgraph then evaluates inline on the main thread, so a Python driver runs inside a
preview job's own init (a scene nothing evaluated is evaluated there, ``icon_preview_initjob``); under default
threading such a driver runs on a worker thread, where these calls are not safe at all. Checked against
doc/angelo/long_jobs.rst ("a kill asked from inside the job's init", "Every icon preview request ... holds the
preview") and reviews r35/r36:
* a driver that refreshes its own scene's thumbnail (``ID.asset_generate_preview``: it kills the preview's job, whose
  init runs, and asks again) runs inside that init, and the thumbnail is drawn: the killed run ends when its init
  returns and the run asked for after the kill starts (before: the kill's timer step freed that new run, leaving a
  blank preview nothing asked for again);
* a driver that closes the window the job belongs to, from inside the job's init, both when the job starts at once
  (it has no timer yet) and when its own timer starts it (queued behind a point-cache bake; another timer of that
  window is next in the timer list): the app keeps running, the job ends with its init and gates nothing, so a later
  scene thumbnail is drawn (before: a window freed in the timer loop freed every tagged timer under the loop, and the
  job stayed running with its timer freed);
* Generate Preview from Object renders the active object (a cube) into a selected asset's preview (a sphere, whose own
  preview differs): drawn, it matches the cube's own large preview, and it is kept while the window draws the large
  previews of the asset, the cube and a control (the control's never-rendered one is drawn, so those draws do ask
  for large previews; a request left marked changed would redraw the asset as the sphere). Before: refused as "not
  the object's own preview", leaving a blank buffer.

Run through ``run_native_suites.py --gui --include test_blender_preview_requests_gui``; check preview-requests-gui.json
for ``success`` and ``phase == "complete"``. The screenshots are the GUI proof.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_waits  # noqa: E402  (the runner's --timeout-scale and machine factor)
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-preview-requests-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "preview-requests-gui.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()
ctx = {}
RESTART = "Requests Restart"           # Its driver refreshes its own thumbnail from the job's init.
CLOSE_FIRST = "Requests Closing First"  # Its driver closes the job's window; the job starts at once.
CLOSE_TIMER = "Requests Closing Timer"  # The same, the job started by its own timer (queued behind a bake).
LATER = "Requests Later"                # Asked for after those: must not wait behind a job that never ends.
calls = {}    # Scene name -> {"runs": n, "in_job": whether a preview job was running (its init) at the first run}.


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["measured"]["driver_calls"] = dict(calls)
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    for draw in ctx.get("header_draws", ()):
        for header in (bpy.types.TOPBAR_HT_upper_bar, bpy.types.STATUSBAR_HT_header):
            header.remove(draw)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_PREVIEW_REQUESTS_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=60):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def drawn(preview):
    """Whether anything was drawn into ``preview`` (an icon's blank buffer is made before its job)."""
    return preview is not None and bool(preview.image_size[0]) and any(preview.image_pixels_float[3::4])


def ran(name):
    return calls.get(name, {}).get("runs", 0)


def requests_hook(frame, name):
    """Driver of each scene's cube: once, acts from inside the thumbnail job's init that evaluates the scene."""
    record = calls.setdefault(name, {"runs": 0})
    record["runs"] += 1
    if record["runs"] == 1:
        record["in_job"] = bpy.app.is_job_running("RENDER_PREVIEW")
        if name == RESTART:
            bpy.data.scenes[RESTART].asset_generate_preview()   # Kills the job whose init runs, asks again.
        elif name in (CLOSE_FIRST, CLOSE_TIMER):
            with bpy.context.temp_override(window=ctx["windows"][name]):
                bpy.ops.wm.window_close()
    return 0.0


def scene_with_cube(name, hooked=True):
    """A scene nothing shows: a camera, a cube (driven by ``requests_hook``), a black world, the cube orange."""
    scene = bpy.data.scenes.new(name)
    camera = bpy.data.objects.new(name + " Camera", bpy.data.cameras.new(name + " Camera"))
    camera.location, camera.rotation_euler = (0.0, -6.0, 0.0), (1.5708, 0.0, 0.0)
    scene.collection.objects.link(camera)
    scene.camera = camera
    mesh = bpy.data.meshes.new(name + " Cube")
    mesh.from_pydata([(x, y, z) for x in (-.75, .75) for y in (-.75, .75) for z in (-.75, .75)], [],
                     [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    cube = bpy.data.objects.new(name + " Cube", mesh)
    scene.collection.objects.link(cube)
    if hooked:
        driver = cube.driver_add("location", 0).driver
        driver.type = 'SCRIPTED'
        driver.expression = 'requests_hook(frame, "%s")' % name
    scene.world = bpy.data.worlds.new(name + " Black")
    scene.world.color = (0.0, 0.0, 0.0)
    shading = scene.display.shading
    shading.background_type, shading.color_type, shading.single_color = 'WORLD', 'SINGLE', (1.0, 0.6, 0.1)
    return scene


def build():
    bpy.app.driver_namespace["requests_hook"] = requests_hook
    for name in (RESTART, CLOSE_FIRST, CLOSE_TIMER):
        scene_with_cube(name)
    scene_with_cube(LATER, hooked=False)
    # Generate Preview from Object: a sphere marked as an asset (its own preview would show a sphere), the active
    # object a cube, and a control mesh whose preview nothing asked for yet.
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0)
    asset = bpy.context.active_object
    asset.name = "Requests Asset"
    asset.asset_mark()
    bpy.ops.mesh.primitive_monkey_add(size=1.5, location=(4.0, 0.0, 0.0))
    control = bpy.context.active_object
    control.name = "Requests Control"
    bpy.ops.mesh.primitive_cube_add(size=1.5, location=(-4.0, 0.0, 0.0))
    active = bpy.context.active_object
    active.name = "Requests Active"
    bpy.context.view_layer.objects.active = active
    ctx["asset"], ctx["control"] = asset, control


def new_window(name):
    with bpy.context.temp_override(window=window(), area=window().screen.areas[0]):
        bpy.ops.wm.window_new()
    ctx.setdefault("windows", {})[name] = next(w for w in bpy.context.window_manager.windows if w != window())
    return ctx["windows"][name]


def start_cloth_bake():
    """A point-cache bake (a document writer) that preview jobs of unevaluated scenes wait behind."""
    scene = window().scene
    side = 64
    verts = [(x / 16.0, y / 16.0, 3.0) for y in range(side) for x in range(side)]
    faces = [(y * side + x, y * side + x + 1, (y + 1) * side + x + 1, (y + 1) * side + x)
             for y in range(side - 1) for x in range(side - 1)]
    mesh = bpy.data.meshes.new("RequestsCloth")
    mesh.from_pydata(verts, [], faces)
    cloth = bpy.data.objects.new("RequestsCloth", mesh)
    scene.collection.objects.link(cloth)
    modifier = cloth.modifiers.new("Cloth", 'CLOTH')
    modifier.settings.quality = 40
    scene.frame_start, scene.frame_end = 1, 250
    modifier.point_cache.frame_start, modifier.point_cache.frame_end = 1, 250
    with bpy.context.temp_override(window=window()):
        bpy.ops.ptcache.bake_all('INVOKE_DEFAULT', bake=True)


def pixels(preview):
    return hash(tuple(preview.image_pixels_float))


def draw_icons(self, _context):
    """Large previews (``template_icon`` asks for ICON_SIZE_PREVIEW, the size Generate Preview writes)."""
    for icon in ctx.get("icons", ()):
        self.layout.template_icon(icon_value=icon, scale=2.0)


def mean_difference(a, b):
    """Mean absolute difference of two previews' pixels (inf when their sizes differ)."""
    if tuple(a.image_size) != tuple(b.image_size):
        return float("inf")
    pa, pb = a.image_pixels_float, b.image_pixels_float
    return sum(abs(x - y) for x, y in zip(pa, pb)) / max(1, len(pa))


def tick():
    from _bpy import _angelo_jobs
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 780 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not qa_boot.started():
                return .3
            build()
            checks["scenes_never_evaluated"] = all(bpy.data.scenes[name].view_layers[0].depsgraph is None
                                                   for name in (RESTART, CLOSE_FIRST, CLOSE_TIMER, LATER))
            bpy.data.scenes[RESTART].asset_generate_preview()
            state["phase"] = "restart"
            return .2
        if phase == "restart":
            if not wait(phase, lambda: drawn(bpy.data.scenes[RESTART].preview)
                        and not bpy.app.is_job_running("RENDER_PREVIEW"), limit=60):
                return .2
            checks["restart_driver_ran_once_inside_the_jobs_init"] = ran(RESTART) == 1 \
                and calls[RESTART].get("in_job") is True
            checks["thumbnail_asked_after_the_kill_is_drawn"] = True
            capture("restart.png")
            with bpy.context.temp_override(window=new_window(CLOSE_FIRST)):
                bpy.data.scenes[CLOSE_FIRST].asset_generate_preview()   # Starts at once: no timer yet.
            state["phase"] = "close_first"
            return .2
        if phase == "close_first":
            if not wait(phase, lambda: ran(CLOSE_FIRST) == 1 and len(bpy.context.window_manager.windows) == 1):
                return .2
            checks["first_run_init_closed_its_window"] = calls[CLOSE_FIRST].get("in_job") is True
            start_cloth_bake()
            state["phase"] = "writer"
            return .2
        if phase == "writer":
            if not wait(phase, lambda: "POINTCACHE" in _angelo_jobs.running_scene_jobs(), limit=30):
                return .1
            second = new_window(CLOSE_TIMER)
            with bpy.context.temp_override(window=second):
                bpy.data.scenes[CLOSE_TIMER].asset_generate_preview()   # Waits behind the bake, on its timer.
            # The next timer in the list is another of that window's: the window's close frees both.
            bpy.context.window_manager.event_timer_add(0.05, window=second)
            ctx["asked"] = time.monotonic()
            state["phase"] = "queued"
            return .1
        if phase == "queued":
            if time.monotonic() - ctx["asked"] < 0.3:
                return .1
            queued = state["measured"]["close_timer_queued"] = {
                "bake_running": "POINTCACHE" in _angelo_jobs.running_scene_jobs(),
                "driver_runs": ran(CLOSE_TIMER), "windows": len(bpy.context.window_manager.windows)}
            checks["timer_job_waits_behind_the_bake"] = queued["bake_running"] and queued["driver_runs"] == 0 \
                and queued["windows"] == 2
            state["phase"] = "close_timer"
            return .2
        if phase == "close_timer":
            if not wait(phase, lambda: ran(CLOSE_TIMER) == 1 and len(bpy.context.window_manager.windows) == 1,
                        limit=240):
                return .2
            checks["timer_started_init_closed_its_window"] = calls[CLOSE_TIMER].get("in_job") is True
            bpy.data.scenes[LATER].asset_generate_preview()
            state["phase"] = "later"
            return .2
        if phase == "later":
            if not wait(phase, lambda: drawn(bpy.data.scenes[LATER].preview)
                        and not bpy.app.is_job_running("RENDER_PREVIEW")
                        and "POINTCACHE" not in _angelo_jobs.running_scene_jobs(), limit=120):
                return .2
            checks["a_later_thumbnail_is_not_held_by_the_closed_windows_jobs"] = True
            asset = ctx["asset"]
            checks["asset_preview_never_asked_before"] = not drawn(asset.preview)
            with bpy.context.temp_override(window=window(), id=asset):
                result = bpy.ops.ed.lib_id_generate_preview_from_object()
            checks["generate_preview_from_object_ran"] = result == {'FINISHED'}
            state["phase"] = "from_object"
            return .2
        if phase == "from_object":
            asset = ctx["asset"]
            if not wait(phase, lambda: drawn(asset.preview) and not bpy.app.is_job_running("RENDER_PREVIEW"),
                        limit=60):
                return .2
            ctx["rendered"] = pixels(asset.preview)
            ctx["active"] = bpy.data.objects["Requests Active"]
            checks["control_never_asked_before"] = not drawn(ctx["control"].preview)
            checks["active_never_asked_before"] = not drawn(ctx["active"].preview)
            # The window now draws the large previews: a draw asks for each one still marked changed.
            ctx["icons"] = [asset.preview.icon_id, ctx["control"].preview_ensure().icon_id,
                            ctx["active"].preview_ensure().icon_id]
            ctx["header_draws"] = [draw_icons]
            for header in (bpy.types.TOPBAR_HT_upper_bar, bpy.types.STATUSBAR_HT_header):
                header.append(draw_icons)
            capture("from-object.png")
            state["phase"] = "from_object_kept"
            return .2
        if phase == "from_object_kept":
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
            if not wait(phase, lambda: drawn(ctx["control"].preview) and drawn(ctx["active"].preview)
                        and not bpy.app.is_job_running("RENDER_PREVIEW"), limit=60):
                return .2
            checks["window_draws_ask_for_large_previews"] = True   # The control's and the cube's were drawn.
            checks["asset_preview_keeps_the_active_objects_render"] = pixels(ctx["asset"].preview) == ctx["rendered"]
            difference = state["measured"]["asset_vs_cube_mean_difference"] = mean_difference(
                ctx["asset"].preview, ctx["active"].preview)
            checks["asset_preview_is_the_cubes_render"] = difference < 0.02
            capture("from-object-kept.png")
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
