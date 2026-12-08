# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Asset Shelf's Media Studio and Generation Flows pills in the running app (1.0.5, ``asset_shelf_add``).

Real default startup and real input (``Window.event_simulate``). No CLI, account, network or inference. In Manual
mode (Director hides the 3D view's shelf), for the
sculpt and the texture paint shelves, at UI scale 1 and 2: the shelf without the pill (*before*, the add-on's pill
off) and with it (*after*), each captured; the pill is drawn where it is recorded (its pixels changed, its teal plus
present: Media Studio's icon and label in light pixels), on the shelf's top edge and inside the 3D view; the pointer over it shows its tooltip; a real click opens
Media Studio in its own window with the 3D tab (sculpt) or the Image tab (texture paint) selected, read from the
Studio window's own pixels (the selected tab is filled in the card-kit teal, the other is not) and its state, and
from its first drawn frame: a draw handler beside Studio's records the tab of every frame drawn after the click, so a
frame of the previous visit's tab (what a person would see) fails.
German (de_DE) is captured too (doc/angelo/studio_entry_points.rst, "Checks every owner runs").

Run through ``run_native_suites.py --gui --include test_blender_asset_shelf_add``; check ``asset-shelf-add.json``
for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import os
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-asset-shelf-add-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "asset-shelf-add.json"
prefs = bpy.context.preferences
prefs.use_preferences_save = False
START_OVERLAP = prefs.system.use_region_overlap
import qa_look  # noqa: E402  The one way a suite changes the look; the run's own is put back.
START_LOOK = qa_look.current()
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "pills": {}, "tabs": {}}
checks = state["checks"]
started = time.monotonic()
LIGHT = (237, 242, 240)   # The pill's icon and label (card_kit.TEXT, studio_toggle.frame_icon).
TEAL = (43, 196, 191)     # card_kit.TEAL in 0-255: a selected Studio tab (studio.PURPLE is that token).
# (case, object mode, Studio tab, UI scale, language): each case shows the shelf, captures it before and after,
# hovers, then clicks.
CASES = (("sculpt", 'SCULPT', "3D", 1.0, "en_US"), ("texture_paint", 'TEXTURE_PAINT', "IMAGE", 1.0, "en_US"),
         ("texture_paint_x2", 'TEXTURE_PAINT', "IMAGE", 2.0, "en_US"), ("sculpt_x2", 'SCULPT', "3D", 2.0, "en_US"),
         ("sculpt_de", 'SCULPT', "3D", 1.0, "de_DE"), ("texture_paint_de_x2", 'TEXTURE_PAINT', "IMAGE", 2.0, "de_DE"),
         ("sculpt_ar", 'SCULPT', "3D", 1.0, "ar_EG"))


def window():
    return bpy.context.window_manager.windows[0]


def windows():
    return bpy.context.window_manager.windows


def view3d():
    areas = [a for a in window().screen.areas if a.type == 'VIEW_3D']
    return max(areas, key=lambda a: a.width * a.height)


def capture(name, target=None):
    path = OUT / name
    with bpy.context.temp_override(window=target or window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def capture_live(name, target=None):
    """Capture the live window framebuffer without forcing an untagged redraw (WM_redraw_windows only)."""
    path = OUT / name
    with bpy.context.temp_override(window=target or window()):
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def area_by_ptr(pointer):
    return next((a for a in window().screen.areas if a.session_uid == pointer), None)


def raw_region(area, kind):
    return next((r for r in area.regions if r.type == kind), None)


def move(x, y, target=None):
    (target or window()).event_simulate(type='MOUSEMOVE', value='NOTHING', x=int(x), y=int(y))


def press(x, y, target=None):
    w = target or window()
    for kind, value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
        w.event_simulate(type=kind, value=value, x=int(x), y=int(y))


def settled():
    """Director's layout and Manual's Media Studio / Generation Flows tabs are in place (studio_workspaces builds
    those tabs by switching the window through them for a moment after startup)."""
    return qa_boot.started()   # Director's layout and Manual's tabs (qa_boot).


def pixels(path):
    """A capture's pixels as an (height, width, 3) array of 0-255 integers, bottom row first (window pixels)."""
    import numpy
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        values = numpy.empty(width * height * 4, dtype=numpy.float32)
        image.pixels.foreach_get(values)
    finally:
        bpy.data.images.remove(image)
    return (values.reshape(height, width, 4)[..., :3] * 255).round().astype(numpy.int32)


def box(px, rect):
    x, y, w, h = (int(round(v)) for v in rect)
    return px[max(0, y):y + h, max(0, x):x + w]


def near(block, color, tolerance=40):
    import numpy
    return float((numpy.abs(block - numpy.array(color)).sum(axis=2) <= tolerance).mean()) if block.size else 0.0


def changed(before, after, rect):
    import numpy
    a, b = box(pixels(before), rect), box(pixels(after), rect)
    return float((numpy.abs(a - b).sum(axis=2) > 24).mean()) if a.size else 0.0


def pill():
    """``(rects by action, labelled, kind)`` of this view's pills as last drawn, or None."""
    from angelo_agent import asset_shelf_add
    place = asset_shelf_add.places.get(view3d().session_uid)
    return (dict(place[1]), place[2], place[3]) if place and place[1] else None


def studio_window():
    """The window showing Media Studio: its own (Director) or the main one on Manual's Media Studio tab."""
    from angelo_agent import studio
    return next((w for w in windows() if w.screen and any(studio.is_studio(a) for a in w.screen.areas)), None)


def studio_state(target):
    from angelo_agent import studio
    area = next((a for a in target.screen.areas if studio.is_studio(a)), None) if target and target.screen else None
    return studio.view(area) if area else {}, area


def tab_colours(path, target):
    """Mean distance from the teal of each tab button, from the Studio window's capture: the selected tab is
    the one filled teal. Hit rectangles are region pixels in layout order; a right-to-left draw mirrors them about
    ``view["mirror"]`` (canvas_rtl.drawn), as Studio's input does. The capture is window pixels."""
    import numpy
    view, area = studio_state(target)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    px = pixels(path)
    found = {}
    mirror = view.get("mirror")
    for rect, action, value in view.get("hits", []):
        if action == "tab":
            x, y, w, h = qa_hit.rect(qa_hit.mirrored_about(mirror), region, rect)
            inner = (x + w * .1, y + h * .15, w * .25, h * .25)   # Fill, not the label.
            block = box(px, inner).reshape(-1, 3)
            found[value] = float(numpy.abs(block - numpy.array(TEAL)).sum(axis=1).mean()) if block.size else 999.0
    return found


FRAMES = []   # (seconds, tab) of every frame Media Studio draws, recorded beside Studio's own draw handler.


def _studio_frame():
    from angelo_agent import studio
    area, region = bpy.context.area, bpy.context.region
    if region is not None and region.type == 'WINDOW' and studio.is_studio(area):
        FRAMES.append((time.monotonic(), studio.view(area).get("kind")))


def set_mode(mode):
    area = view3d()
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=window(), area=area, region=region):
        if bpy.context.object is None or bpy.context.object.type != 'MESH':
            if bpy.context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            bpy.ops.mesh.primitive_cube_add()
        bpy.ops.object.mode_set(mode=mode)
    area.tag_redraw()


EXTRA_HANDLERS = []   # (space_type, handle, region_type) cleaned up on finish.


def remove_extra_handlers():
    while EXTRA_HANDLERS:
        space_type, handle, region_type = EXTRA_HANDLERS.pop()
        try:
            space_type.draw_handler_remove(handle, region_type)
        except Exception:
            pass


def finish(error=None):
    remove_extra_handlers()
    prefs.system.use_region_overlap = START_OVERLAP
    qa_look.restore(START_LOOK)   # The look the run started in, never a fixed English at 1x.
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_ASSET_SHELF_ADD", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=20):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit:
        raise AssertionError("Timed out in " + phase)
    return False


def tick():
    from angelo_agent import asset_shelf_add, canvas_controls
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 300, "Suite timed out"
        case_index = state.get("case", 0)
        name, mode, tab, scale, language = CASES[min(case_index, len(CASES) - 1)]
        if phase == "boot":   # Director hides the 3D view's shelf (director_layout.configure): Manual shows it.
            from angelo_agent import director
            if not settled():
                return .3
            if director.is_director(window()):
                director.request_mode(window(), "MANUAL")
            state["phase"] = "manual"
            return .5
        if phase == "manual":
            from angelo_agent import director, media_shelf
            state["manual_wait"] = {"director": director.is_director(window()), "waiting_on": qa_boot.waiting_on(),
                                    "workspace": window().workspace.name}   # In the report if this times out.
            if not wait(phase, lambda: settled() and not director.is_director(window())):
                return .2
            media_shelf._path = lambda: OUT / media_shelf.FILE   # Keep this run's shelf state isolated.
            space = view3d().spaces.active
            state["shelf_region_shown_in_manual"] = space.show_region_asset_shelf
            if not space.is_property_readonly("show_region_asset_shelf"):   # Editable only where a shelf polls.
                space.show_region_asset_shelf = True   # The person's own layout decides; this suite needs it shown.
            state["phase"] = "empty_collapse_setup"
            return .2
        if phase == "empty_collapse_setup":
            from angelo_agent import media_shelf
            if not wait(phase, lambda: media_shelf.library_name() is not None, limit=30):
                return .3
            set_mode('OBJECT')
            assert media_shelf.show_studio_tab(window()), "show_studio_tab must succeed on Object mode view"
            state["phase"] = "empty_collapse_expanded"
            return .5
        if phase == "empty_collapse_expanded":
            from angelo_agent import shelf_empty
            area = view3d()
            area.tag_redraw()
            def expanded_empty():
                current_pill = pill()
                return (area.session_uid in shelf_empty.places and not asset_shelf_add.collapsed(area)
                        and current_pill is not None and asset_shelf_add.FOLD in current_pill[0])
            if not wait(phase, expanded_empty, limit=20):
                return .2
            empty_box = shelf_empty.places[area.session_uid][1]
            ex, ey = empty_box[0] + empty_box[2] / 2, empty_box[1] + empty_box[3] / 2
            checks["empty_shelf_expanded_button_clickable"] = (
                asset_shelf_add.pill_at(window().session_uid, ex, ey) == (area.session_uid, "empty"))
            capture("shelf-empty-collapse-0-expanded.png")
            fold = pill()[0][asset_shelf_add.FOLD]
            state["empty_collapse"] = {"former_box": [round(v) for v in empty_box], "point": [round(ex), round(ey)]}
            press(fold[0] + fold[2] / 2, fold[1] + fold[3] / 2)
            state["phase"] = "empty_collapse_click"
            return .5
        if phase == "empty_collapse_click":
            from angelo_agent import shelf_empty
            area = view3d()
            area.tag_redraw()
            if not wait(phase, lambda: asset_shelf_add.collapsed(area)
                        and asset_shelf_add.shelf_header(area) is not None and pill() is not None, limit=10):
                return .2
            capture("shelf-empty-collapse-1-collapsed.png")
            ex, ey = state["empty_collapse"]["point"]
            rects = pill()[0]
            clear_of_pills = not any(r[0] <= ex < r[0] + r[2] and r[1] <= ey < r[1] + r[3] for r in rects.values())
            checks["empty_shelf_collapsed_former_spot_clear_of_pills"] = clear_of_pills
            checks["empty_shelf_collapse_clears_cached_button"] = area.session_uid not in shelf_empty.places
            checks["empty_shelf_collapsed_former_spot_not_hit"] = (
                asset_shelf_add.pill_at(window().session_uid, ex, ey) is None)
            state["empty_collapse"]["opened_before"] = list(asset_shelf_add.opened)
            press(ex, ey)
            state["phase"] = "empty_collapse_done"
            return .6
        if phase == "empty_collapse_done":
            capture("shelf-empty-collapse-2-after-click.png")
            checks["empty_shelf_collapsed_click_does_not_open_media_studio"] = (
                asset_shelf_add.opened == state["empty_collapse"]["opened_before"] and studio_window() is None)
            prefs.system.use_region_overlap = True
            fold = pill()[0][asset_shelf_add.FOLD]
            press(fold[0] + fold[2] / 2, fold[1] + fold[3] / 2)
            state["phase"] = "empty_size_ready"
            return .5
        if phase == "empty_size_ready":
            from angelo_agent import shelf_empty
            area = view3d()
            area.tag_redraw()
            def expanded_again():
                current_pill = pill()
                return (area.session_uid in shelf_empty.places and not asset_shelf_add.collapsed(area)
                        and current_pill is not None and "studio" in current_pill[0])
            if not wait(phase, expanded_again, limit=20):
                return .2
            header = asset_shelf_add.shelf_header(area)
            rows = asset_shelf_add.shelf_rows(area)
            state["empty_size"] = {
                "overlap": prefs.system.use_region_overlap,
                "header_before": list(asset_shelf_add._rect(header)),
                "rows_before": list(asset_shelf_add._rect(rows)),
                "pill_before": [round(v) for v in pill()[0]["studio"]],
                "workspace": window().workspace.name,
            }
            capture("shelf-empty-size-0-before.png")
            # Change Display Settings -> Size through Blender's ordinary RNA update path (NC_SPACE|ND_REGIONS_ASSET_SHELF):
            # with Region Overlap enabled, Blender resizes/repaints ASSET_SHELF and moves the header without redrawing WINDOW.
            with bpy.context.temp_override(window=window(), area=area, region=rows):
                shelf = bpy.context.asset_shelf
                assert shelf is not None, "expected active Object-mode asset shelf"
                state["empty_size"]["preview_size_before"] = shelf.preview_size
                shelf.preview_size = 192 if shelf.preview_size < 140 else 64
                state["empty_size"]["preview_size_after"] = shelf.preview_size
            state["phase"] = "empty_size_click"
            return .6
        if phase == "empty_size_click":
            from angelo_agent import shelf_empty
            area = view3d()
            header = asset_shelf_add.shelf_header(area)
            rows = asset_shelf_add.shelf_rows(area)
            if not wait(phase, lambda: header is not None and rows is not None
                        and list(asset_shelf_add._rect(header)) != state["empty_size"]["header_before"]
                        and area.session_uid in shelf_empty.places, limit=15):
                return .2
            header_after = asset_shelf_add._rect(header)
            rows_after = asset_shelf_add._rect(rows)
            empty_box = shelf_empty.places[area.session_uid][1]
            ex, ey = empty_box[0] + empty_box[2] / 2, empty_box[1] + empty_box[3] / 2
            current_pill = pill()
            studio_rect = current_pill[0]["studio"] if current_pill and "studio" in current_pill[0] else None
            state["empty_size"].update({
                "header_after": list(header_after),
                "rows_after": list(rows_after),
                "empty_box": [round(v) for v in empty_box],
                "pill_after": [round(v) for v in studio_rect] if studio_rect else None,
                "drawn_header_after": list(asset_shelf_add._drawn_header.get(area.session_uid, ())),
                "opened_before": list(asset_shelf_add.opened),
            })
            checks["empty_shelf_preview_size_moves_header"] = header_after[1] != state["empty_size"]["header_before"][1]
            checks["empty_shelf_preview_size_viewport_pills_follow_header"] = (
                studio_rect is not None
                and header_after[1] + header_after[3] <= studio_rect[1] <= header_after[1] + header_after[3] + 20 * prefs.system.ui_scale)
            checks["empty_shelf_preview_size_button_remains_clickable"] = (
                asset_shelf_add.pill_at(window().session_uid, ex, ey) == (area.session_uid, "empty"))
            press(ex, ey)
            state["phase"] = "empty_size_opened"
            return .8
        if phase == "empty_size_opened":
            from angelo_agent import studio_toggle
            if not wait(phase, lambda: studio_window() is not None, limit=8):
                return .2
            capture("shelf-empty-size-1-opened.png", studio_window())
            checks["empty_shelf_preview_size_click_opens_media_studio"] = (
                studio_window() is not None and asset_shelf_add.opened[-1:] == ["3d"])
            own = studio_toggle.opened_window(windows())
            if own is not None:
                studio_toggle.close_studio(own)
            else:
                window().workspace = bpy.data.workspaces[state["empty_size"]["workspace"]]
            state["phase"] = "empty_size_closed"
            return .4
        if phase == "empty_size_closed":
            from angelo_agent import studio_toggle
            if not wait(phase, lambda: studio_toggle.opened_window(windows()) is None and len(windows()) == 1
                        and window().workspace.name == state["empty_size"]["workspace"]):
                return .2
            area = view3d()
            rows = asset_shelf_add.shelf_rows(area)
            if rows is not None:
                with bpy.context.temp_override(window=window(), area=area, region=rows):
                    if bpy.context.asset_shelf is not None:
                        bpy.context.asset_shelf.preview_size = state["empty_size"]["preview_size_before"]
            asset_shelf_add.opened.clear()
            state["phase"] = "short_split_setup"
            return .3
        if phase == "short_split_setup":
            from angelo_agent import media_shelf
            prefs.system.use_region_overlap = True
            main_area = view3d()
            factor = max(0.22, min(0.45, 240.0 / max(main_area.height, 400)))
            before_ptrs = {a.session_uid for a in window().screen.areas}
            with bpy.context.temp_override(window=window(), area=main_area):
                bpy.ops.screen.area_split(direction='HORIZONTAL', factor=factor)
            views = [a for a in window().screen.areas if a.type == 'VIEW_3D']
            short_area = min(views, key=lambda a: a.height)
            state["short_split"] = {
                "ptr": short_area.session_uid,
                "new_ptrs": [a.session_uid for a in views if a.session_uid not in before_ptrs],
                "area_height": short_area.height,
                "workspace": window().workspace.name,
            }
            space = short_area.spaces.active
            if not space.is_property_readonly("show_region_asset_shelf"):
                space.show_region_asset_shelf = True
            media_shelf.set_collapsed(window(), short_area, False)
            rows_r = raw_region(short_area, 'ASSET_SHELF')
            if rows_r is not None:
                with bpy.context.temp_override(window=window(), area=short_area, region=rows_r):
                    if bpy.context.asset_shelf is not None:
                        bpy.context.asset_shelf.preview_size = 48
            short_area.tag_redraw()
            state["phase"] = "short_split_visible"
            return .5
        if phase == "short_split_visible":
            short_ptr = state["short_split"]["ptr"]
            short_area = area_by_ptr(short_ptr)
            assert short_area is not None, "short split 3D view disappeared"
            rows_r = raw_region(short_area, 'ASSET_SHELF')
            header_r = raw_region(short_area, 'ASSET_SHELF_HEADER')
            def short_ready():
                from angelo_agent import media_shelf
                place = asset_shelf_add.places.get(short_ptr)
                rects = dict(place[1]) if place and place[1] else {}
                return (rows_r is not None and header_r is not None
                        and asset_shelf_add.shown(rows_r) and asset_shelf_add.shown(header_r)
                        and "studio" in rects and "flows" in rects
                        and short_ptr in media_shelf._applied)
            if not wait(phase, short_ready, limit=15):
                short_area.tag_redraw()
                return .2
            before_path = capture("shelf-short-split-0-visible.png")
            from angelo_agent import media_shelf
            media_shelf.remember("expanded")
            rects = dict(asset_shelf_add.places[short_ptr][1])
            studio_rect = rects["studio"]
            px_before = pixels(before_path)
            sx, sy = studio_rect[0] + studio_rect[2] / 2, studio_rect[1] + studio_rect[3] / 2
            state["short_split"].update({
                "area_height": short_area.height,
                "before_path": str(before_path),
                "old_studio_rect": [round(v, 1) for v in studio_rect],
                "old_point": [round(sx), round(sy)],
                "before_light": round(near(box(px_before, studio_rect), LIGHT), 3),
                "header_before": list(asset_shelf_add._rect(header_r)),
                "rows_before": list(asset_shelf_add._rect(rows_r)),
                "pref_before": media_shelf.remembered(),
                "state_before": media_shelf.state(short_area, window()),
            })
            checks["short_split_initial_pill_visible_and_clickable"] = (
                state["short_split"]["before_light"] > 0.02
                and asset_shelf_add.pill_at(window().session_uid, sx, sy) == (short_ptr, "studio"))
            # Raise Display Settings -> Size through Blender's ordinary RNA update path until one row exceeds the
            # short split height (RGN_FLAG_TOO_SMALL).
            with bpy.context.temp_override(window=window(), area=short_area, region=rows_r):
                shelf = bpy.context.asset_shelf
                assert shelf is not None, "expected active asset shelf in short split view"
                shelf.preview_size = 256
            state["phase"] = "short_split_hidden"
            return .6
        if phase == "short_split_hidden":
            from angelo_agent import media_shelf
            short_ptr = state["short_split"]["ptr"]
            short_area = area_by_ptr(short_ptr)
            rows_r = raw_region(short_area, 'ASSET_SHELF')
            header_r = raw_region(short_area, 'ASSET_SHELF_HEADER')
            # Wait until Blender hides the oversized rows via RGN_FLAG_TOO_SMALL.
            if not wait(phase, lambda: rows_r is not None and header_r is not None
                        and getattr(rows_r, "angelo_is_visible", None) is False
                        and getattr(header_r, "angelo_is_visible", None) is False, limit=15):
                return .2
            sx, sy = state["short_split"]["old_point"]
            state["short_split"].update({
                "rows_hidden_dims": [rows_r.width, rows_r.height],
                "header_hidden_dims": [header_r.width, header_r.height],
                "rows_angelo_is_visible_hidden": getattr(rows_r, "angelo_is_visible", None),
                "header_angelo_is_visible_hidden": getattr(header_r, "angelo_is_visible", None),
                "state_during_overflow": media_shelf.state(short_area, window()),
                "opened_before_hidden_click": list(asset_shelf_add.opened),
            })
            checks["short_split_evaluated_visibility_false_when_too_tall"] = (
                getattr(rows_r, "angelo_is_visible", None) is False
                and getattr(header_r, "angelo_is_visible", None) is False
                and asset_shelf_add.shelf_header(short_area) is None)
            # Option (a): clicking the former pill coordinates immediately sees header.angelo_is_visible == False,
            # passes the click through (does not open Media Studio), drops places, and redraws WINDOW to clear pills.
            press(sx, sy)
            state["phase"] = "short_split_hidden_after_click"
            return .6
        if phase == "short_split_hidden_after_click":
            from angelo_agent import media_shelf
            short_ptr = state["short_split"]["ptr"]
            short_area = area_by_ptr(short_ptr)
            rows_r = raw_region(short_area, 'ASSET_SHELF')
            old_rect = tuple(state["short_split"]["old_studio_rect"])
            hidden_live = capture_live("shelf-short-split-1-hidden.png")
            px_hidden = pixels(hidden_live)
            hidden_light = round(near(box(px_hidden, old_rect), LIGHT), 3)
            hidden_changed = round(changed(state["short_split"]["before_path"], hidden_live, old_rect), 3)
            checks["short_split_old_pill_click_passes_through"] = (
                asset_shelf_add.opened == state["short_split"]["opened_before_hidden_click"]
                and studio_window() is None)
            checks["short_split_click_clears_pills_state_and_live_buffer"] = (
                short_ptr not in asset_shelf_add.places and hidden_changed > 0.2 and hidden_light < 0.01)
            # Trigger a later viewport redraw (also runs media_shelf._sample() while overflowed):
            # evaluated visibility keeps pills hidden, and MUST 2 keeps saved preference ("expanded") unchanged.
            short_area.tag_redraw()
            after_redraw = capture("shelf-short-split-2-after-redraw.png")
            px_redraw = pixels(after_redraw)
            redraw_light = round(near(box(px_redraw, old_rect), LIGHT), 3)
            header_r = raw_region(short_area, 'ASSET_SHELF_HEADER')
            band_y = int(qa_hit.xy(qa_hit.RAW, header_r, 0, header_r.height + asset_shelf_add.LIFT)[1])
            stale_band = (old_rect[0], band_y, old_rect[2], old_rect[3])
            stale_band_light = round(near(box(px_redraw, stale_band), LIGHT), 3)
            state["short_split"].update({
                "hidden_light": hidden_light,
                "hidden_changed": hidden_changed,
                "after_redraw_light": redraw_light,
                "after_redraw_stale_band_light": stale_band_light,
                "places_present_after_redraw": short_ptr in asset_shelf_add.places,
                "pref_after_overflow": media_shelf.remembered(),
                "state_after_overflow": media_shelf.state(short_area, window()),
            })
            checks["short_split_later_redraw_keeps_pills_hidden"] = (
                short_ptr not in asset_shelf_add.places and redraw_light < 0.01 and stale_band_light < 0.01)
            checks["must2_overflow_preserves_saved_shelf_preference"] = (
                media_shelf.state(short_area, window()) == "expanded" and media_shelf.remembered() == "expanded")
            # Documented Option (a) limit: shrinking preview_size back from RGN_FLAG_TOO_SMALL requires resizing the
            # split area tall enough for stock Blender to clear TOO_SMALL and re-layout the shelf.
            with bpy.context.temp_override(window=window(), area=short_area, region=rows_r):
                shelf = bpy.context.asset_shelf
                assert shelf is not None, "expected active asset shelf to restore size"
                shelf.preview_size = 48
            # Close the sibling 3D split so short_area expands in place to full height and clears RGN_FLAG_TOO_SMALL.
            sibling = next((a for a in window().screen.areas if a.type == 'VIEW_3D' and a.session_uid != short_ptr), None)
            assert sibling is not None, "expected sibling 3D view from split"
            with bpy.context.temp_override(window=window(), area=sibling):
                bpy.ops.screen.area_close()
            state["phase"] = "short_split_restored"
            return .6
        if phase == "short_split_restored":
            short_ptr = state["short_split"]["ptr"]
            short_area = area_by_ptr(short_ptr)
            rows_r = raw_region(short_area, 'ASSET_SHELF')
            header_r = raw_region(short_area, 'ASSET_SHELF_HEADER')
            def restored_ready():
                place = asset_shelf_add.places.get(short_ptr)
                rects = dict(place[1]) if place and place[1] else {}
                return (rows_r is not None and header_r is not None
                        and getattr(rows_r, "angelo_is_visible", None) is True
                        and getattr(header_r, "angelo_is_visible", None) is True
                        and "studio" in rects)
            if not wait(phase, restored_ready, limit=15):
                short_area.tag_redraw()
                return .2
            restored_live = capture_live("shelf-short-split-3-restored.png")
            rects = dict(asset_shelf_add.places[short_ptr][1])
            studio_rect = rects["studio"]
            restored_light = round(near(box(pixels(restored_live), studio_rect), LIGHT), 3)
            nx, ny = studio_rect[0] + studio_rect[2] / 2, studio_rect[1] + studio_rect[3] / 2
            state["short_split"].update({
                "rows_angelo_is_visible_restored": getattr(rows_r, "angelo_is_visible", None),
                "header_angelo_is_visible_restored": getattr(header_r, "angelo_is_visible", None),
                "restored_studio_rect": [round(v, 1) for v in studio_rect],
                "restored_light": restored_light,
            })
            checks["short_split_shrink_restores_evaluated_visibility"] = (
                getattr(rows_r, "angelo_is_visible", None) is True
                and getattr(header_r, "angelo_is_visible", None) is True)
            checks["short_split_shrink_restores_pills_on_header"] = (
                restored_light > 0.02
                and header_r.y + header_r.height <= studio_rect[1] <= header_r.y + header_r.height + 20 * prefs.system.ui_scale)
            press(nx, ny)
            state["phase"] = "short_split_opened"
            return .8
        if phase == "short_split_opened":
            from angelo_agent import studio_toggle
            if not wait(phase, lambda: studio_window() is not None, limit=8):
                return .2
            capture("shelf-short-split-4-opened.png", studio_window())
            checks["short_split_restored_pill_click_opens_media_studio"] = (
                studio_window() is not None and asset_shelf_add.opened[-1:] == ["3d"])
            own = studio_toggle.opened_window(windows())
            if own is not None:
                studio_toggle.close_studio(own)
            else:
                window().workspace = bpy.data.workspaces[state["short_split"]["workspace"]]
            state["phase"] = "short_split_cleanup"
            return .4
        if phase == "short_split_cleanup":
            from angelo_agent import studio_toggle
            if not wait(phase, lambda: studio_toggle.opened_window(windows()) is None and len(windows()) == 1
                        and window().workspace.name == state["short_split"]["workspace"]):
                return .2
            short_area = area_by_ptr(state["short_split"]["ptr"])
            if short_area is not None and len([a for a in window().screen.areas if a.type == 'VIEW_3D']) > 1:
                with bpy.context.temp_override(window=window(), area=short_area):
                    bpy.ops.screen.area_close()
            asset_shelf_add.opened.clear()
            state["phase"] = "header_hidden_empty_setup"
            return .3
        if phase == "header_hidden_empty_setup":
            # MUST 3: rows visible + header hidden (screen.region_toggle) -> stop the modal cleanly first by hiding
            # the shelf, then show rows with header hidden in one tick so NO pills ever draw and shelf_empty._draw()
            # must start the passive modal from scratch, survive WINDOW redraws, hover, and open Media Studio on click.
            from angelo_agent import shelf_empty
            area = view3d()
            live_ptrs = {a.session_uid for a in window().screen.areas}
            for stale_ptr in [p for p in list(asset_shelf_add.places) if p not in live_ptrs]:
                asset_shelf_add._forget(stale_ptr, window().session_uid)
            for stale_ptr in [p for p in list(shelf_empty.places) if p not in live_ptrs]:
                shelf_empty.forget(stale_ptr, window().session_uid)
            state["header_hidden_empty"] = {"ptr": area.session_uid, "workspace": window().workspace.name}
            with bpy.context.temp_override(window=window(), area=area):
                area.spaces.active.show_region_asset_shelf = False
            area.tag_redraw()
            move(area.x + area.width / 2, area.y + area.height / 2)
            state["phase"] = "header_hidden_empty_arm"
            return .4
        if phase == "header_hidden_empty_arm":
            from angelo_agent import input_policy, shelf_empty
            ptr = state["header_hidden_empty"]["ptr"]
            area = area_by_ptr(ptr)
            state["header_hidden_empty"]["arm_diag"] = {
                "modal": input_policy.handler_running(window(), asset_shelf_add.IDENTITY),
                "places": list(asset_shelf_add.places.keys()),
                "empty_places": list(shelf_empty.places.keys()),
            }
            if not wait(phase, lambda: not input_policy.handler_running(window(), asset_shelf_add.IDENTITY)
                        and ptr not in asset_shelf_add.places and ptr not in shelf_empty.places, limit=10):
                area.tag_redraw()
                move(area.x + area.width / 2, area.y + area.height / 2)
                return .2
            # Show rows and immediately toggle header off before any draw so asset_shelf_add never populates places.
            header_r = raw_region(area, 'ASSET_SHELF_HEADER')
            with bpy.context.temp_override(window=window(), area=area):
                area.spaces.active.show_region_asset_shelf = True
            with bpy.context.temp_override(window=window(), area=area, region=header_r):
                bpy.ops.screen.region_toggle(region_type='ASSET_SHELF_HEADER')
            area.tag_redraw()
            state["phase"] = "header_hidden_empty_hover"
            return .5
        if phase == "header_hidden_empty_hover":
            from angelo_agent import input_policy, media_shelf, shelf_empty
            ptr = state["header_hidden_empty"]["ptr"]
            area = area_by_ptr(ptr)
            rows_r = raw_region(area, 'ASSET_SHELF')
            header_r = raw_region(area, 'ASSET_SHELF_HEADER')
            if not wait(phase, lambda: rows_r is not None and header_r is not None
                        and getattr(rows_r, "angelo_is_visible", None) is True
                        and getattr(header_r, "angelo_is_visible", None) is False
                        and ptr not in asset_shelf_add.places
                        and ptr in shelf_empty.places
                        and input_policy.handler_running(window(), asset_shelf_add.IDENTITY), limit=15):
                area.tag_redraw()
                return .2
            # Force another WINDOW redraw to prove _draw() keeps shelf_empty alive while header is hidden.
            area.tag_redraw()
            capture("shelf-header-hidden-0-visible-empty.png")
            box_r = shelf_empty.places.get(ptr, (None, None))[1]
            assert box_r is not None, "shelf_empty.places must survive WINDOW redraw when header is hidden"
            ex, ey = box_r[0] + box_r[2] / 2, box_r[1] + box_r[3] / 2
            state["header_hidden_empty"].update({
                "box": [round(v, 1) for v in box_r],
                "point": [round(ex), round(ey)],
                "modal_running": input_policy.handler_running(window(), asset_shelf_add.IDENTITY),
                "pref": media_shelf.remembered(),
            })
            checks["must3_header_hidden_rows_visible_keeps_empty_button_and_modal"] = (
                getattr(rows_r, "angelo_is_visible", None) is True
                and getattr(header_r, "angelo_is_visible", None) is False
                and ptr not in asset_shelf_add.places and ptr in shelf_empty.places
                and input_policy.handler_running(window(), asset_shelf_add.IDENTITY)
                and asset_shelf_add.pill_at(window().session_uid, ex, ey) == (ptr, "empty"))
            move(ex, ey)
            state["phase"] = "header_hidden_empty_click"
            return .4
        if phase == "header_hidden_empty_click":
            from angelo_agent import shelf_empty
            ptr = state["header_hidden_empty"]["ptr"]
            if not wait(phase, lambda: ptr in shelf_empty.hovered, limit=10):
                return .2
            checks["must3_header_hidden_empty_button_hovers"] = True
            ex, ey = state["header_hidden_empty"]["point"]
            press(ex, ey)
            state["phase"] = "header_hidden_empty_opened"
            return .8
        if phase == "header_hidden_empty_opened":
            from angelo_agent import studio_toggle
            if not wait(phase, lambda: studio_window() is not None, limit=8):
                return .2
            capture("shelf-header-hidden-1-opened.png", studio_window())
            checks["must3_header_hidden_empty_button_opens_media_studio"] = (
                studio_window() is not None and asset_shelf_add.opened[-1:] == ["3d"])
            own = studio_toggle.opened_window(windows())
            if own is not None:
                studio_toggle.close_studio(own)
            else:
                window().workspace = bpy.data.workspaces[state["header_hidden_empty"]["workspace"]]
            state["phase"] = "header_hidden_empty_restore"
            return .4
        if phase == "header_hidden_empty_restore":
            from angelo_agent import studio_toggle
            if not wait(phase, lambda: studio_toggle.opened_window(windows()) is None and len(windows()) == 1
                        and window().workspace.name == state["header_hidden_empty"]["workspace"]):
                return .2
            area = area_by_ptr(state["header_hidden_empty"]["ptr"])
            header_r = raw_region(area, 'ASSET_SHELF_HEADER')
            if header_r is not None and getattr(header_r, "angelo_is_visible", True) is False:
                with bpy.context.temp_override(window=window(), area=area, region=header_r):
                    bpy.ops.screen.region_toggle(region_type='ASSET_SHELF_HEADER')
                area.tag_redraw()
            asset_shelf_add.opened.clear()
            state["phase"] = "cross_editor_file_browser_setup"
            return .4
        if phase == "cross_editor_file_browser_setup":
            # Cross-editor proof 1 (MUST 1): File Browser (SPACE_FILE) with dynamic-size RGN_TYPE_UI / RGN_TYPE_EXECUTE
            # forced into RGN_FLAG_TOO_SMALL must have strictly 0 idle window redraws over >= 0.6 s.
            main_area = view3d()
            before_ptrs = {a.session_uid for a in window().screen.areas}
            factor = max(0.05, min(0.09, 56.0 / max(main_area.height, 400)))
            with bpy.context.temp_override(window=window(), area=main_area):
                bpy.ops.screen.area_split(direction='HORIZONTAL', factor=factor)
            fb_area = next(a for a in window().screen.areas if a.session_uid not in before_ptrs)
            # Keep the pointer over the upper 3D view (not over a File Browser row) during the idle redraw check.
            upper = next((a for a in window().screen.areas if a.type == 'VIEW_3D' and a.session_uid != fb_area.session_uid), main_area)
            move(upper.x + upper.width / 2, upper.y + upper.height / 2)
            fb_area.type = 'FILE_BROWSER'
            fb_area.ui_type = 'FILES'
            fb_area.tag_redraw()
            state["cross_editor"] = {"fb_ptr": fb_area.session_uid, "fb_draws": 0}
            state["phase"] = "cross_editor_file_browser_arm"
            return .4
        if phase == "cross_editor_file_browser_arm":
            fb_ptr = state["cross_editor"]["fb_ptr"]
            fb_area = area_by_ptr(fb_ptr)
            assert fb_area is not None, "File Browser area disappeared"
            ui_r = raw_region(fb_area, 'UI')
            exec_r = raw_region(fb_area, 'EXECUTE')
            if not wait(phase, lambda: ui_r is not None
                        and (getattr(ui_r, "angelo_is_visible", None) is False
                             or (exec_r is not None and getattr(exec_r, "angelo_is_visible", None) is False)),
                        limit=15):
                fb_area.tag_redraw()
                return .2
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
            state["cross_editor"].update({
                "fb_height": fb_area.height,
                "fb_ui_visible": getattr(ui_r, "angelo_is_visible", None),
                "fb_exec_visible": getattr(exec_r, "angelo_is_visible", None) if exec_r else None,
                "fb_draws": 0,
                "fb_armed_at": time.monotonic(),
            })
            def _count_fb():
                if bpy.context.area is not None and bpy.context.area.session_uid == fb_ptr:
                    state["cross_editor"]["fb_draws"] += 1
            handle = bpy.types.SpaceFileBrowser.draw_handler_add(_count_fb, (), 'WINDOW', 'POST_PIXEL')
            EXTRA_HANDLERS.append((bpy.types.SpaceFileBrowser, handle, 'WINDOW'))
            state["phase"] = "cross_editor_file_browser_verify"
            return .65
        if phase == "cross_editor_file_browser_verify":
            elapsed = time.monotonic() - state["cross_editor"]["fb_armed_at"]
            if elapsed < 0.55:
                return .15
            remove_extra_handlers()
            idle_draws = state["cross_editor"]["fb_draws"]
            state["cross_editor"]["fb_elapsed_s"] = round(elapsed, 3)
            checks["cross_editor_file_browser_too_small_zero_idle_redraws"] = (
                elapsed >= 0.5 and idle_draws == 0)
            fb_area = area_by_ptr(state["cross_editor"]["fb_ptr"])
            if fb_area is not None:
                # Toggle full-area once on the File Browser so stock Blender's ED_screen_state_toggle calls
                # ui::blocklist_free on file_draw_list's region blocks before screen.area_close().
                with bpy.context.temp_override(window=window(), area=fb_area):
                    bpy.ops.screen.screen_full_area()
                    bpy.ops.screen.screen_full_area()
                fb_area = next((a for a in window().screen.areas if a.type == 'FILE_BROWSER'), None)
                if fb_area is not None:
                    with bpy.context.temp_override(window=window(), area=fb_area):
                        bpy.ops.screen.area_close()
            state["phase"] = "cross_editor_compositor_setup"
            return .3
        if phase == "cross_editor_compositor_setup":
            # Cross-editor proof 2 (MUST 4): Compositor (SPACE_NODE, Region Overlap ON, NODE_AST_compositor shelf)
            # changing shelf.preview_size must increment RGN_TYPE_WINDOW draw count by strictly +0.
            prefs.system.use_region_overlap = True
            main_area = view3d()
            before_ptrs = {a.session_uid for a in window().screen.areas}
            with bpy.context.temp_override(window=window(), area=main_area):
                bpy.ops.screen.area_split(direction='HORIZONTAL', factor=0.45)
            comp_area = next(a for a in window().screen.areas if a.session_uid not in before_ptrs)
            comp_area.type = 'NODE_EDITOR'
            comp_area.ui_type = 'CompositorNodeTree'
            comp_area.tag_redraw()
            state["cross_editor"].update({"comp_ptr": comp_area.session_uid, "comp_win_draws": 0, "comp_shelf_draws": 0})
            state["phase"] = "cross_editor_compositor_change"
            return .5
        if phase == "cross_editor_compositor_change":
            comp_ptr = state["cross_editor"]["comp_ptr"]
            comp_area = area_by_ptr(comp_ptr)
            assert comp_area is not None, "Compositor area disappeared"
            space = comp_area.spaces.active
            if not space.is_property_readonly("show_region_asset_shelf") and not space.show_region_asset_shelf:
                space.show_region_asset_shelf = True
                comp_area.tag_redraw()
            rows_r = raw_region(comp_area, 'ASSET_SHELF')
            def comp_ready():
                if rows_r is None or getattr(rows_r, "angelo_is_visible", None) is not True:
                    return False
                with bpy.context.temp_override(window=window(), area=comp_area, region=rows_r):
                    return bpy.context.asset_shelf is not None
            if not wait(phase, comp_ready, limit=15):
                comp_area.tag_redraw()
                return .2
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=3)
            state["cross_editor"]["comp_win_draws"] = 0
            state["cross_editor"]["comp_shelf_draws"] = 0
            state["cross_editor"]["comp_rows_h_before"] = rows_r.height
            def _count_comp_win():
                if bpy.context.area is not None and bpy.context.area.session_uid == comp_ptr:
                    state["cross_editor"]["comp_win_draws"] += 1
            def _count_comp_shelf():
                if bpy.context.area is not None and bpy.context.area.session_uid == comp_ptr:
                    state["cross_editor"]["comp_shelf_draws"] += 1
            h_win = bpy.types.SpaceNodeEditor.draw_handler_add(_count_comp_win, (), 'WINDOW', 'POST_PIXEL')
            h_shf = bpy.types.SpaceNodeEditor.draw_handler_add(_count_comp_shelf, (), 'ASSET_SHELF', 'POST_PIXEL')
            EXTRA_HANDLERS.append((bpy.types.SpaceNodeEditor, h_win, 'WINDOW'))
            EXTRA_HANDLERS.append((bpy.types.SpaceNodeEditor, h_shf, 'ASSET_SHELF'))
            state["phase"] = "cross_editor_compositor_settle"
            return .5
        if phase == "cross_editor_compositor_settle":
            comp_ptr = state["cross_editor"]["comp_ptr"]
            comp_area = area_by_ptr(comp_ptr)
            rows_r = raw_region(comp_area, 'ASSET_SHELF')
            state["cross_editor"]["comp_win_draws_idle"] = state["cross_editor"]["comp_win_draws"]
            state["cross_editor"]["comp_win_draws"] = 0
            state["cross_editor"]["comp_shelf_draws"] = 0
            state["cross_editor"]["comp_rows_h_before"] = rows_r.height
            with bpy.context.temp_override(window=window(), area=comp_area, region=rows_r):
                shelf = bpy.context.asset_shelf
                state["cross_editor"]["comp_shelf_idname"] = shelf.bl_idname
                state["cross_editor"]["comp_preview_before"] = shelf.preview_size
                shelf.preview_size = 160 if shelf.preview_size < 100 else 48
                state["cross_editor"]["comp_preview_after"] = shelf.preview_size
            state["phase"] = "cross_editor_compositor_verify"
            return .5
        if phase == "cross_editor_compositor_verify":
            comp_ptr = state["cross_editor"]["comp_ptr"]
            comp_area = area_by_ptr(comp_ptr)
            rows_r = raw_region(comp_area, 'ASSET_SHELF')
            if not wait(phase, lambda: state["cross_editor"]["comp_shelf_draws"] > 0
                        or (rows_r is not None and rows_r.height != state["cross_editor"]["comp_rows_h_before"]),
                        limit=10):
                return .2
            remove_extra_handlers()
            state["cross_editor"]["comp_rows_h_after"] = rows_r.height if rows_r else None
            checks["cross_editor_compositor_preview_size_zero_window_draws"] = (
                state["cross_editor"]["comp_win_draws"] == 0
                and (state["cross_editor"]["comp_shelf_draws"] > 0
                     or state["cross_editor"]["comp_rows_h_after"] != state["cross_editor"]["comp_rows_h_before"]))
            if comp_area is not None:
                with bpy.context.temp_override(window=window(), area=comp_area):
                    bpy.ops.screen.area_close()
            prefs.system.use_region_overlap = START_OVERLAP
            asset_shelf_add.opened.clear()
            state["phase"] = "mode"
            return .3
        if phase == "mode":   # Off for the before picture: the shelf as stock Blender draws it.
            state.setdefault("enabled", asset_shelf_add.enabled)   # The pills show in every run; off only here.
            asset_shelf_add.enabled = lambda: False
            qa_look.apply(language=language, scale=scale)
            set_mode(mode)
            state["phase"] = "shelf"
            return .5
        if phase == "shelf":
            if not wait(phase + name, lambda: asset_shelf_add.shelf_header(view3d()) is not None):
                return .2
            state["before"] = str(capture("shelf-{}-0-before.png".format(name)))
            asset_shelf_add.enabled = state["enabled"]
            view3d().tag_redraw()
            state["phase"] = "pill"
            return .4
        if phase == "pill":
            if not wait(phase + name, lambda: pill() is not None):
                return .2
            after = capture("shelf-{}-1-after.png".format(name))
            rects, labelled, kind = pill()
            rect = rects["studio"]
            header = asset_shelf_add.shelf_header(view3d())
            region = next(r for r in view3d().regions if r.type == 'WINDOW')
            px = pixels(after)
            record = {"rects": {a: [round(v) for v in r] for a, r in rects.items()}, "labelled": labelled,
                      "kind": kind, "scale": prefs.system.ui_scale}
            for action, r in rects.items():
                record[action] = {"changed": round(changed(state["before"], after, r), 3),
                                  "light": round(near(box(px, r), LIGHT), 3)}
            state["pills"][name] = record
            checks[name + "_both_pills_drawn_where_recorded"] = all(
                record[a]["changed"] > 0.3 and record[a]["light"] > 0.02 for a in ("studio", "flows"))
            checks[name + "_media_studio_then_generation_flows"] = rects["studio"][0] < rects["flows"][0]
            checks[name + "_labelled_at_this_width"] = labelled
            checks[name + "_pill_on_the_shelf_top_edge_inside_the_view"] = (
                header.y + header.height <= rect[1] <= header.y + header.height + 20 * prefs.system.ui_scale
                and rect[0] >= region.x and rect[0] + rect[2] <= region.x + region.width)
            checks[name + "_pill_scales_with_the_interface"] = abs(
                rect[3] - asset_shelf_add.HEIGHT * prefs.system.ui_scale) < 1.5
            checks[name + "_pill_asks_for_the_shelf_tab"] = kind == tab.lower()
            canvas_controls.last_tip = None
            move(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
            state["phase"] = "hover"
            return .4
        if phase == "hover":
            if not wait(phase + name, lambda: (view3d().session_uid, "studio") in asset_shelf_add._hover
                        and canvas_controls.last_tip is not None, limit=8):
                return .2
            capture("shelf-{}-2-hover.png".format(name))
            checks[name + "_pointer_over_it_shows_the_tooltip"] = True
            rect = pill()[0]["studio"]
            state["workspace"] = window().workspace.name   # Manual's Media Studio tab replaces it; restored after.
            FRAMES.clear()
            state["clicked_at"] = time.monotonic()
            press(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
            state["phase"] = "opened"
            return .6
        if phase == "opened":
            if not wait(phase + name, lambda: studio_window() is not None and studio_state(studio_window())[0]
                        .get("hits") and studio_state(studio_window())[0].get("kind") == tab and FRAMES):
                return .2
            target = studio_window()
            path = capture("shelf-{}-3-media-studio.png".format(name), target)
            view, _area = studio_state(target)
            colours = tab_colours(path, target)
            other = "IMAGE" if tab == "3D" else "3D"
            retries = state.setdefault("recaptures", {}).setdefault(name, 0)
            if abs(colours.get(tab, 0) - colours.get(other, 0)) < 60 and retries < 5:
                state["recaptures"][name] = retries + 1   # Not drawn yet (a new window's first frames): look again.
                return .4
            # What a person sees: every frame Studio drew since the click, the first one included.
            wrong = [kind for _at, kind in FRAMES].index(tab) if tab in [k for _a, k in FRAMES] else len(FRAMES)
            state.setdefault("frames", {})[name] = {"drawn": len(FRAMES), "before_the_tab": wrong,
                                                    "first_ms": round((FRAMES[0][0] - state["clicked_at"]) * 1000)}
            checks[name + "_its_first_frame_shows_its_tab"] = wrong == 0
            from angelo_agent import studio_toggle
            own = studio_toggle.opened_window(windows())
            state["tabs"][name] = {"state": view.get("kind"), "teal_distance": colours,
                                   "route": "its own window" if own is not None else "Manual's Media Studio tab"}
            checks[name + "_click_opens_media_studio_on_its_tab"] = (
                view.get("kind") == tab and colours.get(tab, 999) + 60 < colours.get(other, 0))
            if own is not None:
                studio_toggle.close_studio(own)
            else:
                window().workspace = bpy.data.workspaces[state["workspace"]]
            state["phase"] = "closed"
            return .4
        if phase == "closed":
            from angelo_agent import studio_toggle
            if not wait(phase + name, lambda: studio_toggle.opened_window(windows()) is None and len(windows()) == 1
                        and window().workspace.name == state["workspace"]):
                return .2
            state["case"] = case_index + 1
            state["phase"] = "mode" if state["case"] < len(CASES) else "complete"
            if state["phase"] == "complete":
                checks["every_open_was_through_the_one_opener"] = asset_shelf_add.opened == [
                    c[2].lower() for c in CASES]
                rect = pill()[0]["flows"]   # Generation Flows, last: its tab (Manual) or popup.
                press(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
                state["phase"] = "flows"
                return .8
            return .2
        if phase == "flows":
            if not wait(phase, lambda: asset_shelf_add.opened[-1:] == ["flows"], limit=8):
                return .2
            capture("shelf-flows-opened.png")
            checks["generation_flows_pill_opens_flows"] = True
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:   # noqa: BLE001 (the suite reports any failure in its receipt)
        finish(error)
        return None
    return .2


_frame_handler = bpy.types.SpaceConsole.draw_handler_add(_studio_frame, (), 'WINDOW', 'POST_PIXEL')
bpy.app.timers.register(tick, first_interval=.5)
