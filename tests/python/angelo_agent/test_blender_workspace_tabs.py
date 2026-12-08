# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Manual's workspace tabs never cut a word: the tabs that do not fit whole go behind "+N" (Angelo 2.2.0).

Real default startup, simulated input, no account. 2.2.0 issue this pins (test_blender_studio_discoverability): with
Studio and Flows labelled, Manual's fifteen workspace tabs ran past the top bar's left region and Blender clipped the
last one mid-word ("Compo"). ``template_ID_tabs`` (interface_template_id.cc) now shows, in order, the tabs that fit
whole, always the active one, and puts the rest behind a "+N" button at the row's end (Blender never mirrors the top
bar, so in Arabic too) that opens a search of just them. In Manual, in English, German and Arabic at Resolution
Scale 1 and in English at 2, read from the drawn buttons (``_angelo_jobs.region_buttons``): every tab drawn lies
wholly inside its region, the active one is drawn, "+N" is drawn whole after the last tab exactly when tabs are
hidden and counts them with its label whole, nothing of the row (menus, tabs, "+N", the add button) is cut, the first
hidden tab (in the row's order) had no room, and Studio and Flows are labelled at scale 1 (``top_bar_fit.compact``);
captured. Then, with a project open (Blender's Project menu joins the bar), across Resolution Scales 1 to 1.6 in 0.05
steps, crossing the scale where Studio and Flows lose their labels: nothing of the row is ever cut, so Python's
reservation (``top_bar_fit.left_width``) never promises the C++ row room it does not get. Then a real click on "+N",
Down and Return switch to a hidden workspace, whose tab is then drawn.

Run through ``run_native_suites.py --gui --include test_blender_workspace_tabs``; check ``workspace-tabs.json`` for
``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import re
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
import qa_look  # noqa: E402  (interface language and scale, restored on exit)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-workspace-tabs-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "workspace-tabs.json"
prefs = bpy.context.preferences
START = qa_look.current()   # The look the run started with, restored after each
# sweep and at the end (never a fixed English at 1x: a variant's language or scale stays the variant's).
prefs.use_preferences_save = False
CASES = [("en_US", 1.0), ("de_DE", 1.0), ("ar_EG", 1.0), ("en_US", 2.0), ("en_US", 3.0), ("en_US", 4.0)]
# The w1024 variant (a 1024 x 700 window): Resolution Scale 3 and 4 only, where 4 cannot hold every control (about
# 12.8 UI units against the bar's least 16.6): the row is cut there, and panning the header reaches its end (review N1).
SMALL = bool(os.environ.get("ANGELO_TABS_SMALL"))
if SMALL:
    CASES = [("en_US", 3.0), ("en_US", 4.0)]
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "cases": {}, "todo": list(CASES)}
checks = state["checks"]
started = time.monotonic()
OVERFLOW = re.compile(r"\+(\d+)$")


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def record_left_region(self, context):
    """The top bar is a global area (not in ``screen.areas``): its left region, as it draws, in window pixels."""
    region = context.region
    if region is not None and region.alignment != 'RIGHT':
        state["left"] = (region.x, region.y, region.width, region.height)


def tabs_region():
    """The top bar's left region (its menus and the workspace tabs), in window pixels, as last drawn."""
    return state["left"]


def left_buttons():
    """Every button drawn in the top bar's left region (menus, tabs, "+N", the add button): (label, rect)."""
    from _bpy import _angelo_jobs
    x0, y0, w0, h0 = tabs_region()
    return [(label or "", (x, y, w, h)) for pointer, _block, label, _idname, x, y, w, h in _angelo_jobs.region_buttons()
            if pointer == window().as_pointer() and y0 - 1 <= y and y + h <= y0 + h0 + 1 and w > 0
            and x0 - 1 <= x < x0 + w0]


def drawn():
    """The tab row as drawn now: {workspace name: rect} and the "+N" button (count, rect) or None."""
    names = {workspace.name for workspace in bpy.data.workspaces}
    tabs, overflow = {}, None
    for label, rect in left_buttons():
        found = OVERFLOW.match(label)
        if label in names:
            tabs[label] = rect
        elif found:
            overflow = (int(found.group(1)), rect)
    return tabs, overflow


def text_width(label):
    import blf
    blf.size(0, prefs.ui_styles[0].widget.points * prefs.system.ui_scale)
    return blf.dimensions(0, label)[0]


def unit():
    return round(18 * prefs.system.ui_scale) + 2 * prefs.system.pixel_size


def nothing_cut():
    """Every button of the left region lies wholly inside it: the menus, the tabs, "+N" and the add button."""
    x0, _, w0, _ = tabs_region()
    return all(rect[0] + rect[2] <= x0 + w0 + 0.5 for _, rect in left_buttons())


def check_case(tag):
    from angelo_agent import top_bar_fit
    tabs, overflow = drawn()
    x0, _, w0, _ = tabs_region()
    hidden = sorted({workspace.name for workspace in bpy.data.workspaces} - set(tabs))
    whole = lambda rect: x0 - 0.5 <= rect[0] and rect[0] + rect[2] <= x0 + w0 + 0.5   # noqa: E731
    room = top_bar_fit.rooms.get(window().session_uid, {})
    behind = room.get("level") == top_bar_fit.TAB_SHORT   # Even the active tab may be behind "+N" (review T-S4).
    checks["every_tab_drawn_is_whole_" + tag] = (bool(tabs) or behind) and all(whole(rect) for rect in tabs.values())
    active = window().workspace.name
    # Shortened to the room left, or behind "+N" too where even that has no room (review T-S4).
    checks["the_active_tab_is_drawn_" + tag] = active in tabs or (
        room.get("level") == top_bar_fit.TAB_SHORT and active in hidden)
    fits = bool(room) and room["left"] + room["right"] <= room["width"]   # The model has room for the row's least.
    if fits:
        checks["the_row_is_whole_where_the_bar_has_room_" + tag] = nothing_cut()   # "+N" and "+" whole.
    # The model is never narrower than the right side as drawn (its gaps and separator counted; review N2).
    drawn_right = room.get("right_drawn")
    checks["the_model_holds_the_drawn_right_side_" + tag] = drawn_right is not None and drawn_right <= room["right"] + 1
    if hidden:
        checks["plus_n_counts_the_hidden_tabs_" + tag] = bool(overflow) and overflow[0] == len(hidden)
        checks["plus_n_is_at_the_rows_end_" + tag] = bool(overflow) and all(
            overflow[1][0] >= rect[0] + rect[2] - 0.5 for rect in tabs.values())
        if fits:   # Narrower than the bar's least, the header is cut and pans to it ("pan").
            checks["plus_n_is_whole_" + tag] = bool(overflow) and whole(overflow[1])
        # Its label whole beside the menu arrow the button draws (2.2.0 first build: "+13" drew as "+1").
        label_w = text_width("+%d" % overflow[0]) if overflow else 0
        checks["plus_n_label_is_whole_" + tag] = bool(overflow) and overflow[1][2] >= label_w + 1.5 * unit()
    else:
        checks["no_plus_n_when_every_tab_fits_" + tag] = overflow is None
    room = top_bar_fit.rooms.get(window().session_uid, {})
    if room.get("level", 99) < top_bar_fit.STUDIO_ICONS:   # While labelled, the row has all Python promised it (a
        checks["nothing_of_the_row_is_cut_" + tag] = nothing_cut()   # window too narrow even for icons clips).
    if hidden:   # The first hidden tab (in the row's order) really had no room: no gap a tab would have fitted in.
        order = sorted(bpy.data.workspaces, key=lambda ws: (ws.angelo_tab_order, ws.name))
        first = next(ws.name for ws in order if ws.name in hidden)
        # The row keeps half a unit free at its end (interface_template_id.cc, id_tabs_shown): not a tab's room.
        free = x0 + w0 - 0.5 * unit() - max(rect[0] + rect[2] for _, rect in left_buttons())
        freed = overflow[1][2] if overflow and len(hidden) == 1 else 0   # "+N" goes when its one tab shows.
        checks["the_first_hidden_tab_had_no_room_" + tag] = text_width(first) + unit() > free + freed - 1
    room = top_bar_fit.rooms.get(window().session_uid, {})
    if tag.endswith("-1"):
        checks["studio_and_flows_labelled_" + tag] = room.get("level", 99) < top_bar_fit.STUDIO_ICONS
    from _bpy import _angelo_jobs   # The right side as drawn, each button (calibrates the model's gaps).
    right = [(label or "", (x, w)) for pointer, _block, label, _idname, x, y, w, h in _angelo_jobs.region_buttons()
             if pointer == window().as_pointer() and y >= tabs_region()[1] - 1 and x >= x0 + w0 - 1]
    state["cases"][tag] = {"tabs": sorted(tabs), "hidden": hidden, "overflow": overflow, "room": dict(room),
                           "region": tabs_region(), "buttons": left_buttons(), "right_buttons": right,
                           "unit": unit()}
    capture("workspace-tabs-%s.png" % tag)


def finish(error=None):
    qa_look.restore(START)
    if state.get("project_folder"):   # Review N-b: the project made for the sweep goes with the run.
        import shutil
        shutil.rmtree(state["project_folder"], ignore_errors=True)
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_WORKSPACE_TABS", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=20):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit:
        raise AssertionError("Timed out in " + phase)
    return False


def key(kind):
    x0, y0, w0, h0 = tabs_region()
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=int(x0 + w0 / 2), y=int(y0 - 200))


def tick():  # noqa: C901  (one branch per phase)
    from angelo_agent import director
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 280, "Suite timed out"
        if phase == "boot":
            if not state.get("recording"):
                bpy.types.TOPBAR_HT_upper_bar.append(record_left_region)
                state["recording"] = True
            if not (qa_boot.started() and "left" in state):
                return .3
            if director.is_director(window()):
                director.request_mode(window(), "MANUAL", persist=False)
                return .5
            state["phase"] = "case"
            return .5
        if phase == "case":
            if not state["todo"] and SMALL:   # The small window checks its cases and the pan, nothing more.
                checks["a_small_case_was_cut_and_panned"] = bool(state.get("panned"))
                state["phase"] = "complete"
                finish()
                return None
            if not state["todo"]:
                state["phase"] = "open"
                qa_look.apply(language="en_US", scale=2.0)   # Where tabs are hidden.
                return 1.0
            language, scale = state["todo"].pop(0)
            qa_look.apply(language=language, scale=scale)
            state["measure"] = "%s-%g" % (language, scale)
            state["phase"] = "measure"
            return 1.0
        if phase == "project":   # Blender's Project menu joins the top bar while a project is open (top_bar_fit).
            qa_look.apply(language="en_US")
            folder = state["project_folder"] = tempfile.mkdtemp(prefix="angelo-tabs-project-")   # finish() removes it.
            with bpy.context.temp_override(window=window()):
                bpy.ops.project.new(name="Tabs QA", directory=folder)
            checks["a_project_is_open"] = bool(bpy.data.project)
            state["sweep"] = [round(1.0 + 0.08 * step, 2) for step in range(21)]
            state["phase"] = "sweep"
            return .2
        if phase == "sweep":   # Across scales: wherever Studio and Flows are labelled, nothing of the row is cut.
            from angelo_agent import top_bar_fit
            if "sweeping" in state:
                capture("settle.png")
                level = top_bar_fit.rooms.get(window().session_uid, {}).get("level", 99)
                cut = not nothing_cut()
                state.setdefault("swept", {})[state.pop("sweeping")] = {"level": level, "cut": cut}
            if state["sweep"]:
                state["sweeping"] = state["sweep"].pop(0)
                qa_look.apply(scale=state["sweeping"])
                return .8
            swept = state.get("swept", {})
            # While Studio and Flows are labelled, the row has all Python promised it (a window too narrow even for
            # icons clips the row as upstream does: nothing to give way there).
            checks["with_a_project_nothing_of_the_row_is_cut_while_labelled"] = bool(swept) and not any(
                entry["cut"] and entry["level"] < top_bar_fit.STUDIO_ICONS for entry in swept.values())
            checks["the_sweep_crosses_the_label_threshold"] = len({entry["level"] < top_bar_fit.STUDIO_ICONS
                                                                    for entry in swept.values()}) == 2
            capture("workspace-tabs-project.png")
            state["phase"] = "complete"
            finish()
            return None
        if phase == "measure":
            capture("settle.png")   # A full redraw: the tabs and Angelo's buttons at this language and scale.
            tag = state.pop("measure")
            check_case(tag)
            state["phase"] = "case"
            if not nothing_cut():   # A window narrower than the bar's least: the header pans to the row's end.
                state["pan"], state["phase"] = {"tag": tag, "step": 0}, "pan"
            return .2
        if phase == "pan":   # Wheel over the row (then Ctrl+wheel), as a person reaches a cut header's end.
            pan = state["pan"]
            if nothing_cut() or pan["step"] >= 40:
                checks["panning_reaches_the_rows_end_" + pan["tag"]] = nothing_cut()
                pan["buttons"] = left_buttons()
                capture("workspace-tabs-%s-panned.png" % pan["tag"])
                state.setdefault("panned", []).append(pan)
                state.pop("pan")
                state["phase"] = "case"
                return .2
            x0, y0, w0, h0 = tabs_region()
            kind = 'WHEELDOWNMOUSE' if pan["step"] % 20 < 10 else 'WHEELUPMOUSE'
            window().event_simulate(type=kind, value='PRESS', x=int(x0 + w0 / 2), y=int(y0 + h0 / 2),
                                    ctrl=pan["step"] >= 20)
            pan["step"] += 1
            pan["how"] = ("Ctrl+" if pan["step"] > 20 else "") + kind
            return .1
        if phase == "open":
            tabs, overflow = drawn()
            if not wait(phase, lambda: drawn()[1] is not None):
                return .3
            state["before"] = window().workspace.name
            state["hidden_before"] = sorted({w.name for w in bpy.data.workspaces} - set(tabs))
            x, y, w, h = overflow[1]
            qa_input.press(window(), int(x + w / 2), int(y + h / 2))
            state["phase"] = "pick"
            return .8
        if phase == "pick":
            capture("workspace-tabs-overflow-open.png")
            key('DOWN_ARROW')
            key('RET')
            state["phase"] = "picked"
            return 1.0
        if phase == "picked":
            if not wait(phase, lambda: window().workspace.name != state["before"]):
                return .3
            name = window().workspace.name
            checks["plus_n_opens_a_hidden_workspace"] = name in state["hidden_before"]
            capture("workspace-tabs-after-pick.png")
            checks["the_picked_workspace_tab_is_drawn"] = name in drawn()[0]
            qa_look.restore(START)
            state["phase"] = "right_only"
            return 1.0
        if phase == "right_only":   # Review T-S3: only the right side grows (a longer mode name), one layout a step.
            from angelo_agent import chat_toggle, top_bar_fit
            if top_bar_fit.rooms.get(window().session_uid, {}).get("level", 99) >= top_bar_fit.MENUS_FOLDED:
                state["right_only"] = "the menus are folded already at the start look: nothing to cross"
                state["phase"] = "project"
                return .2
            state["mode_names"], state["growth"] = director.mode_names, 1
            state["phase"] = "right_only_grow"
            return .1
        if phase == "right_only_grow":   # Longer each step until the bar's level crosses MENUS_FOLDED.
            from angelo_agent import chat_toggle, top_bar_fit
            level = top_bar_fit.rooms.get(window().session_uid, {}).get("level", 0)
            if state["growth"] > 1 and level >= top_bar_fit.MENUS_FOLDED:
                # The left region is laid out before the right one: on the very draw that crossed, its menus fold.
                state["right_only"] = {"growth": state["growth"], "level": level,
                                       "folded": [label for label, _ in left_buttons()]}
                director.mode_names = state.pop("mode_names")
                chat_toggle.redraw_top_bars()
                state["phase"] = "right_only_back"
                return .5
            if state["growth"] >= 256:
                raise AssertionError("the mode name never made the top bar fold its menus")
            names, state["growth"] = state["mode_names"], state["growth"] * 2
            director.mode_names = lambda k=state["growth"]: (names()[0] * k, names()[1] * k)   # The right side alone.
            chat_toggle.redraw_top_bars()   # One redraw of the top bar (a global area: redraw_timer skips it).
            return .5
        if phase == "right_only_back":
            menu = bpy.app.translations.pgettext_iface("File")
            state["right_only"]["unfolded"] = [label for label, _ in left_buttons()]
            checks["the_menus_fold_in_the_layout_the_right_side_grows"] = menu not in state["right_only"]["folded"]
            checks["the_menus_unfold_in_the_layout_it_shrinks_back"] = menu in state["right_only"]["unfolded"]
            state["phase"] = "scenes"
            return .2
        if phase == "scenes":   # The scene menu (top_bar_fit.SCENE_MENU) picks a linked scene of a local one's name.
            local = window().scene
            library, name = OUT / "scenes-library.blend", local.name
            local.name = name + " (local)"   # A library scene of the very same name, saved alone, then linked in.
            shot = bpy.data.scenes.new(name)
            bpy.data.libraries.write(str(library), {shot}, fake_user=True)
            bpy.data.scenes.remove(shot)
            local.name = name
            with bpy.data.libraries.load(str(library), link=True) as (source, target):
                target.scenes = [local.name]
            linked = next(scene for scene in bpy.data.scenes if scene.library and scene.name == local.name)
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.top_bar_scene(session_uid=linked.session_uid)
            checks["the_scene_menu_picks_the_linked_scene_of_the_same_name"] = window().scene == linked
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.top_bar_scene(session_uid=local.session_uid)
            checks["the_scene_menu_picks_the_local_one_back"] = window().scene == local
            state["phase"] = "project"   # Last: the project stays open.
            return .5
    except Exception as error:   # noqa: BLE001  A suite reports, never hangs.
        finish(error)
        return None
    return .3


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
