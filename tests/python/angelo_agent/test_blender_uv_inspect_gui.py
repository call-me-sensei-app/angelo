# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV inspection in a real window (doc/angelo/uv_inspect.rst): the overlay as a person reaches and reads it.

Generic meshes with problems known by construction: ``Panel`` (a 6 x 6 grid island, a mirrored quad, a quad outside
the 0 to 1 square, a quad 0.02 from the grid) and ``Bolt`` (a second object whose quad covers a corner of the grid).

* ``angelo.uv_inspect`` (the chat bar's + menu row) opens the UV Editing workspace and turns the overlay on;
* the overlay's counts (``SpaceUVEditor.inspect_*``) become current and equal ``bpy_extras.uv_inspect`` on the
  same objects and settings (both objects checked together);
* the screenshot is red inside the overlap against the same pixel with the overlay hidden, and a clean face never
  changes; switching Overlapping off shows that face's next problem (too close: cyan) with the counts kept and
  current (no new analysis);
* moving Bolt's UVs away in the edit mesh updates the overlay: no overlap left (nothing here asks for a redraw while
  it waits: the counts become current by themselves, and a draw handler sees the idle editor draw a frame with them);
* Select Inspected selects the mirrored face;
* a 160,000-face grid in Edit Mode: time from a UV change to current counts, and the frame time meanwhile
  (observed, not checked: timing is a benchmark's);
* closing a second UV editor while its worker still runs (the cache cancels and joins it), then reloading the start-up
  file with Load UI off while the remaining editor's worker runs: the editor survives and drops the previous
  document's result (current, nothing counted), then counts a new mesh of the new document.

Run through ``run_native_suites.py --gui --include test_blender_uv_inspect_gui``; check ``uv-inspect-gui.json``
for ``success`` and ``phase == "complete"``; screenshots beside it. No provider, account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bmesh
import bpy

assert not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-uv-inspect-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
from bpy_extras import uv_inspect  # noqa: E402
import addon_utils  # noqa: E402
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)   # The + menu row's operator.
import qa_hit  # noqa: E402  (window pixels of a region point)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate; its first tab build switches windows)

state = {"success": False, "checks": {}, "observed": {}, "phase": "setup", "screenshots": []}
checks, observed = state["checks"], state["observed"]
TICK = 0.1
run = {"started": time.monotonic()}
TIMEOUT = 420.0


def write():
    (OUT / "uv-inspect-gui.json").write_text(json.dumps(state, indent=2, default=str))


def window():
    return bpy.context.window_manager.windows[0]


def uv_editor():
    """The window's largest UV editor: (area, region, space), or None."""
    areas = [a for a in window().screen.areas if a.type == 'IMAGE_EDITOR' and a.spaces.active.mode == 'UV']
    if not areas:
        return None
    area = max(areas, key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW'), area.spaces.active


def add_quads(bm, uv, start_x, rects):
    for index, (x0, y0, x1, y1) in enumerate(rects):
        verts = [bm.verts.new((start_x + index * 2.0 + dx, dy, 0.0)) for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1))]
        face = bm.faces.new(verts)
        for loop, co in zip(face.loops, ((x0, y0), (x1, y0), (x1, y1), (x0, y1))):
            loop[uv].uv = co


def make_object(name, build):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")
    build(bm, uv)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def panel(bm, uv):
    grid = bmesh.ops.create_grid(bm, x_segments=6, y_segments=6, size=1.0, calc_uvs=False)
    for face in {face for vert in grid["verts"] for face in vert.link_faces}:
        for loop in face.loops:
            loop[uv].uv = (0.1 + (loop.vert.co.x + 1.0) * 0.2, 0.1 + (loop.vert.co.y + 1.0) * 0.2)   # 0.1 to 0.5
    add_quads(bm, uv, 4.0, [(0.75, 0.1, 0.65, 0.2),     # mirrored
                            (0.9, 0.7, 1.15, 0.8),      # out of bounds
                            (0.52, 0.3, 0.6, 0.4)])     # 0.02 from the grid: too close at 1024 px, 4 mips


def bolt(bm, uv):
    add_quads(bm, uv, 20.0, [(0.4, 0.4, 0.6, 0.6)])      # covers the grid's top right corner


def counts(space):
    e = space.uv_editor
    return {"faces": e.inspect_faces, "islands": e.inspect_islands, "stacked": e.inspect_stacked_islands,
            "overlap": (e.inspect_overlap_faces, e.inspect_overlap_islands),
            "padding": (e.inspect_padding_faces, e.inspect_padding_islands),
            "flipped": (e.inspect_flipped_faces, e.inspect_flipped_islands),
            "bounds": (e.inspect_bounds_faces, e.inspect_bounds_islands)}


def api_counts(space, objects):
    e = space.uv_editor
    result = uv_inspect.inspect(objects, texture_size=e.inspect_texture_size, mips=e.inspect_mips,
                                include_hidden=False)
    return {"faces": result["faces"], "islands": result["islands"], "stacked": result["stacked_islands"],
            "overlap": (result["overlap"]["faces"], result["overlap"]["islands"]),
            "padding": (result["padding"]["faces"], result["padding"]["islands"]),
            "flipped": (result["flipped"]["faces"], result["flipped"]["islands"]),
            "bounds": (result["out_of_bounds"]["faces"], result["out_of_bounds"]["islands"])}


def on_draw():
    """Every UV editor frame: when it was drawn and the counts it drew with (read-only)."""
    space = bpy.context.space_data
    if space is not None and getattr(space, "mode", None) == 'UV':
        e = space.uv_editor
        run.setdefault("draws", []).append((time.monotonic(), e.inspect_is_current, e.inspect_overlap_faces,
                                            e.inspect_faces))


def redraw():
    found = uv_editor()
    if found:
        found[0].tag_redraw()


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(name)
    return path


def pixel(path, u, v):
    """The screenshot's colour at UV (u, v) of the UV editor."""
    area, region, _space = uv_editor()
    x, y = region.view2d.view_to_region(u, v, clip=False)
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        px, py = (int(c) for c in qa_hit.xy(qa_hit.RAW, region, x, y))
        index = 4 * (py * width + px)
        rgba = tuple(image.pixels[index:index + 4])
    finally:
        bpy.data.images.remove(image)
    return [round(c, 3) for c in rgba]


def redness(rgba):
    return rgba[0] - 0.5 * (rgba[1] + rgba[2])


def move_uvs(obj, du, dv):
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    for face in bm.faces:
        for loop in face.loops:
            loop[layer].uv = (loop[layer].uv[0] + du, loop[layer].uv[1] + dv)
    bmesh.update_edit_mesh(obj.data)


def tick():
    try:
        if time.monotonic() - run["started"] > TIMEOUT:
            raise TimeoutError("UV inspection GUI timed out in " + state["phase"])
        phase = state["phase"]
        if phase == "setup":
            bpy.context.preferences.view.show_splash = False
            bpy.data.batch_remove(tuple(bpy.data.objects))
            run["panel"] = make_object("Panel", panel)
            run["bolt"] = make_object("Bolt", bolt)
            for obj in bpy.context.scene.objects:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = run["panel"]
            with bpy.context.temp_override(window=window()):
                result = bpy.ops.angelo.uv_inspect()
            observed["open"] = sorted(result)
            run["draw_handler"] = bpy.types.SpaceImageEditor.draw_handler_add(on_draw, (), 'WINDOW', 'POST_PIXEL')
            state["phase"] = "open"
            return TICK
        if phase == "open":
            found = uv_editor()
            if not found or not found[2].uv_editor.show_inspect or run["panel"].mode != 'EDIT':
                if found and run["panel"].mode != 'EDIT':
                    with bpy.context.temp_override(window=window()):
                        bpy.ops.object.mode_set(mode='EDIT')
                return TICK
            area, region, space = found
            checks["plus_menu_opens_uv_editing_with_the_overlay"] = (
                window().workspace.name == "UV Editing" and space.uv_editor.show_inspect)
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.mesh.select_all(action='SELECT')
                bpy.ops.image.view_all(fit_view=True)
            state["phase"], run["since"] = "wait_on", time.monotonic()
            return TICK
        if phase in {"wait_on", "wait_fixed"}:
            # No redraw is asked for here: an idle editor must show the worker's result by itself.
            area, region, space = uv_editor()
            if not space.uv_editor.inspect_is_current or space.uv_editor.inspect_faces == 0:
                return TICK
            if phase == "wait_fixed" and space.uv_editor.inspect_overlap_faces != 0 \
                    and time.monotonic() - run["since"] < 10:
                return TICK
            if phase == "wait_fixed":
                # The idle editor draws the new result itself (the timer's notifier): a frame after the move with
                # current counts and no overlap, before anything here captures or redraws.
                drawn = [d for d in run.get("draws", []) if d[0] > run["since"] and d[1] and d[2] == 0 and d[3] > 0]
                if not drawn and time.monotonic() - run["since"] < 10:
                    return TICK
                observed["idle_frames_after_move"] = len(drawn)
                checks["idle_editor_draws_the_new_result"] = bool(drawn)
            seen = counts(space)
            expected = api_counts(space, [run["panel"], run["bolt"]])
            if phase == "wait_on":
                observed["counts_on"] = seen
                checks["overlay_counts_equal_the_api"] = seen == expected
                checks["overlap_across_objects"] = seen["overlap"][1] == 2
                checks["each_problem_found"] = (seen["flipped"] == (1, 1) and seen["bounds"] == (1, 1)
                                                and seen["padding"][0] > 0)
                shot = capture("uv-inspect-on.png")
                run["pixels_on"] = {"overlap": pixel(shot, 0.45, 0.45), "clean_grid": pixel(shot, 0.2, 0.2)}
                observed["pixels_on"] = run["pixels_on"]
                space.uv_editor.show_inspect = False
                shot = capture("uv-inspect-hidden.png")
                run["pixels_hidden"] = {"overlap": pixel(shot, 0.45, 0.45), "clean_grid": pixel(shot, 0.2, 0.2)}
                observed["pixels_hidden"] = run["pixels_hidden"]
                space.uv_editor.show_inspect = True
                space.uv_editor.inspect_overlap = False
                run["counts_before_toggle"] = seen
                state["phase"] = "toggled"
                return TICK
            observed["counts_fixed"] = seen
            checks["moving_uvs_updates_the_overlay"] = seen["overlap"] == (0, 0) and seen == expected
            capture("uv-inspect-fixed.png")
            area, region, space = uv_editor()
            # With UV Sync Selection the editor shows every face, selected or not (without it, only the selected).
            bpy.context.scene.tool_settings.use_uv_select_sync = True
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.mesh.select_all(action='DESELECT')
                result = bpy.ops.uv.inspect_select(type={'FLIPPED'})
            bm = bmesh.from_edit_mesh(run["panel"].data)
            selected = [f.index for f in bm.faces if f.select]
            observed["select_flipped"] = {"result": sorted(result), "selected": selected}
            checks["select_inspected_selects_the_mirrored_face"] = len(selected) == 1
            state["phase"] = "dense"
            return TICK
        if phase == "toggled":
            area, region, space = uv_editor()
            shot = capture("uv-inspect-overlap-off.png")
            off = {"overlap": pixel(shot, 0.45, 0.45), "clean_grid": pixel(shot, 0.2, 0.2)}
            observed["pixels_overlap_off"] = off
            on, hidden = run["pixels_on"], run["pixels_hidden"]
            # The same pixels with the overlay hidden, on, and on with Overlapping off: the overlap turns red; with
            # Overlapping off it shows its next problem's colour (it is too close too: cyan, so bluer); a clean face
            # never changes.
            checks["red_inside_the_overlap"] = redness(on["overlap"]) > redness(hidden["overlap"]) + 0.15
            checks["overlapping_off_shows_the_next_problem"] = off["overlap"][2] > on["overlap"][2] + 0.1
            checks["clean_faces_unchanged"] = all(
                max(abs(a - b) for a, b in zip(on["clean_grid"], other["clean_grid"])) < 0.02 for other in (off, hidden))
            checks["switching_a_problem_keeps_the_counts"] = (space.uv_editor.inspect_is_current
                                                             and counts(space) == run["counts_before_toggle"])
            space.uv_editor.inspect_overlap = True
            move_uvs(run["bolt"], 0.0, 0.35)    # Bolt's quad to v 0.75-0.95, clear of the grid.
            state["phase"], run["since"] = "wait_fixed", time.monotonic()
            return TICK
        if phase == "dense":
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode='OBJECT')
            dense = make_object("Dense", lambda bm, uv: None)
            bm = bmesh.new()
            bm.loops.layers.uv.new("UVMap")   # Before the grid: calc_uvs fills an existing layer only.
            bmesh.ops.create_grid(bm, x_segments=400, y_segments=400, size=1.0, calc_uvs=True)
            bm.to_mesh(dense.data)
            bm.free()
            for obj in bpy.context.scene.objects:
                obj.select_set(obj == dense)
            bpy.context.view_layer.objects.active = dense
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode='EDIT')
            state["phase"], run["since"] = "dense_first", time.monotonic()
            return TICK
        if phase in {"dense_first", "dense_change"}:
            area, region, space = uv_editor()
            redraw()
            frame_started = time.perf_counter()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.wm.redraw_timer(type='DRAW', iterations=1)
            run.setdefault("frames", []).append(time.perf_counter() - frame_started)
            observed[phase + "_progress"] = {"seconds": round(time.monotonic() - run["since"], 2),
                                             "frames": len(run["frames"]),
                                             "last_frame_ms": round(1000 * run["frames"][-1], 1),
                                             "faces": space.uv_editor.inspect_faces,
                                             "current": space.uv_editor.inspect_is_current}
            if not space.uv_editor.inspect_is_current or space.uv_editor.inspect_faces < 160000:
                return 0.01
            took = time.monotonic() - run["since"]
            frames = sorted(run.pop("frames"))
            run["draws"] = []
            observed[phase] = {"seconds_to_current": round(took, 3), "frames": len(frames),
                               "frame_ms_median": round(1000 * frames[len(frames) // 2], 2),
                               "frame_ms_max": round(1000 * frames[-1], 2),
                               "counts": counts(space)}
            if phase == "dense_first":
                move_uvs(bpy.context.view_layer.objects.active, 0.001, 0.0)
                state["phase"], run["since"] = "dense_change", time.monotonic()
                return TICK
            checks["dense_counts_current"] = space.uv_editor.inspect_faces == 160000
            capture("uv-inspect-dense.png")
            state["phase"] = "teardown"
            return TICK
        if phase == "teardown":
            # A second UV editor beside the first, drawn once so its own worker starts on the moved grid, then
            # closed at once: its cache cancels the worker and joins it.
            area, region, space = uv_editor()
            before = {a.session_uid for a in window().screen.areas}
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.screen.area_split(direction='VERTICAL', factor=0.5)
            extra = next(a for a in window().screen.areas if a.session_uid not in before)
            extra.ui_type = 'UV'
            extra.spaces.active.uv_editor.show_inspect = True
            move_uvs(bpy.context.view_layer.objects.active, 0.001, 0.0)
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.redraw_timer(type='DRAW_WIN', iterations=1)
            closed = extra.session_uid
            started = time.perf_counter()
            with bpy.context.temp_override(window=window(), area=extra,
                                           region=next(r for r in extra.regions if r.type == 'WINDOW')):
                bpy.ops.screen.area_close()
            observed["close_with_worker_ms"] = round(1000 * (time.perf_counter() - started), 1)
            run["closed"] = closed
            state["phase"] = "closed"
            return TICK
        if phase == "closed":
            # The next event-loop pass: the app is alive, the editor is gone and the first one still works.
            area, region, space = uv_editor()
            checks["closing_an_editor_with_a_worker_running"] = (
                all(a.session_uid != run["closed"] for a in window().screen.areas) and space.uv_editor.show_inspect)
            # Leaving Edit Mode while a worker runs: the very next frame counts nothing, current (no old triangles).
            dense = bpy.context.view_layer.objects.active
            move_uvs(dense, 0.001, 0.0)
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.redraw_timer(type='DRAW_WIN', iterations=1)
            pending = not space.uv_editor.inspect_is_current
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode='OBJECT')
                bpy.ops.wm.redraw_timer(type='DRAW_WIN', iterations=1)
            e = uv_editor()[2].uv_editor
            observed["object_mode_first_frame"] = {"pending_before": pending, "current": e.inspect_is_current,
                                                   "faces": e.inspect_faces}
            checks["object_mode_first_frame_is_empty"] = pending and e.inspect_is_current and e.inspect_faces == 0
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode='EDIT')
            state["phase"], run["since"] = "rearm", time.monotonic()
            return TICK
        if phase == "rearm":
            # Back in Edit Mode: wait for the grid's own current counts, so the reload starts from a populated result.
            e = uv_editor()[2].uv_editor
            if not (e.inspect_is_current and e.inspect_faces == 160000) and time.monotonic() - run["since"] < 30:
                return TICK
            observed["before_reload"] = {"faces": e.inspect_faces, "current": e.inspect_is_current}
            run["space"] = uv_editor()[2].as_pointer()
            state["phase"] = "reload"
            return TICK
        if phase == "reload":
            # The remaining editor's worker is running (a new layout, drawn once) when the start-up file is read
            # with Load UI off: the editor is kept, so its timer must outlive the load and finish the job.
            move_uvs(bpy.context.view_layer.objects.active, 0.001, 0.0)
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.redraw_timer(type='DRAW_WIN', iterations=1)
            # The 160,000-face analysis takes far longer than one draw: the worker is running now.
            observed["pending_before_reload"] = not uv_editor()[2].uv_editor.inspect_is_current
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.read_homefile(load_ui=False, use_empty=True)
            # Before any draw of the new document: the same kept editor shows none of the old one's 160,000 faces.
            space = uv_editor()[2]
            e = space.uv_editor
            observed["right_after_reload"] = {"faces": e.inspect_faces, "current": e.inspect_is_current,
                                              "same_editor": space.as_pointer() == run["space"]}
            checks["old_counts_gone_at_once"] = (observed["before_reload"]["faces"] == 160000
                                                 and observed["before_reload"]["current"]
                                                 and observed["pending_before_reload"]
                                                 and space.as_pointer() == run["space"]
                                                 and e.inspect_faces == 0 and not e.inspect_is_current)
            state["phase"], run["since"] = "reloaded", time.monotonic()
            return TICK
        if phase == "reloaded":
            # The kept editor drops the previous document's result: current, and nothing counted, in the empty file.
            found = uv_editor()
            current = bool(found) and found[2].uv_editor.inspect_is_current and found[2].uv_editor.inspect_faces == 0
            if not current and time.monotonic() - run["since"] < 20:
                return TICK
            observed["reload"] = {"editor_kept": bool(found), "seconds": round(time.monotonic() - run["since"], 2),
                                  "current": current}
            checks["load_clears_the_previous_document"] = current and observed["pending_before_reload"]
            # The same editor then counts a mesh of the new document.
            run["after"] = make_object("After", lambda bm, uv: add_quads(bm, uv, 0.0, [(0.1, 0.1, 0.3, 0.3),
                                                                                         (0.2, 0.2, 0.4, 0.4)]))
            bpy.context.view_layer.objects.active = run["after"]
            run["after"].select_set(True)
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode='EDIT')
            area, region, space = uv_editor()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.mesh.select_all(action='SELECT')
            state["phase"], run["since"] = "after_reload", time.monotonic()
            return TICK
        if phase == "after_reload":
            area, region, space = uv_editor()
            e = space.uv_editor
            done = e.inspect_is_current and e.inspect_faces == 2
            if not done and time.monotonic() - run["since"] < 20:
                return TICK
            observed["after_reload"] = counts(space)
            checks["load_keeps_the_editor_and_counts_the_new_document"] = done and e.inspect_overlap_faces == 2
            state["success"] = all(checks.values())
            state["phase"] = "complete"
            write()
            print("ANGELO_UV_INSPECT_GUI_OK" if state["success"] else "ANGELO_UV_INSPECT_GUI_FAILED",
                  json.dumps(sorted(k for k, v in checks.items() if not v)), flush=True)
            if os.environ.get("ANGELO_QA_KEEP_OPEN") != "1":
                bpy.ops.wm.quit_blender()
            return None
    except Exception as error:
        state.update(success=False, phase="failed", error=str(error), traceback=traceback.format_exc())
        write()
        print(state["traceback"], flush=True)
        bpy.ops.wm.quit_blender()
        return None
    return TICK


bpy.app.timers.register(qa_boot.gated(tick), first_interval=1, persistent=True)   # It reloads the start-up file.
