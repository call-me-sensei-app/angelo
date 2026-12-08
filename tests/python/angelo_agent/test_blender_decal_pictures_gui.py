# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals from a person's own pictures in the running app, through every entry point a person or the agent uses
(doc/angelo/decals.rst, "Your own pictures").

Real default startup (Director Mode with the chat), real input (``Window.event_simulate``), a stand-in ``codex``
app-server whose scripted turn makes the agent's script call (``fake_provider_cli.py``: no account, network or
inference). Four pictures drawn and saved by the suite, none used while the feature was built:

1. the Decals card's Your Pictures group, empty, then **Add Pictures…**: Blender's file browser, the folder shown,
   every picture selected (A), Accept; the card opens again on Your Pictures with a drawn tile for each;
2. the scan's tile, Where it shows > Dark Parts (kept on the picture); the shield's tile, Place on a Surface, a click on
   the crate: the decal passes its checks; Esc; the view (the hand tool's outline gone) shows it; Ctrl+Z takes it
   away, Ctrl+Shift+Z brings it back;
3. from a Solid view, the card again: Place All on Crate puts every picture on the crate as one set, every check
   passing, and the view switches to Material Preview to show them;
4. from a Solid view, Blender's own file drop (``wm.drop_import_file``, the route an OS drop takes) of two pictures on
   the selected crate: the photo drop card's Use as decals sticks both there;
5. the agent: a scripted ``angelo_execute_python`` call adding a picture new to the scene by path and placing it with
   ``decal_place(images=...)``, approved by the person's press on its card: it runs and its decal passes its checks.

Run through ``run_native_suites.py --gui --include test_blender_decal_pictures_gui``; check
``decal-pictures-gui.json`` for ``success`` and ``phase == "complete"``. The screenshots are the GUI proof.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-decal-pictures-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_boot  # noqa: E402
import qa_hit  # noqa: E402
import qa_input  # noqa: E402
import qa_waits  # noqa: E402
from angelo_agent import product_env  # noqa: E402
import decal_pictures_gui_support as g  # noqa: E402
from decals_card_support import (  # noqa: E402  (the decals suites' stateless helpers)
    build_scene, card, card_hit, crate_point, decals, has_hit, key, move, pixels_around, press, view3d, window)

product_env.clear('DISABLE_DEFAULT_CHAT')
fake_provider_cli.sign_in(os.environ["HOME"], "codex")
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5",
                  ANGELO_FAKE_CLI_CODEX_TURNS="ok")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "decal-pictures-gui.json"
PICTURES, AGENT_FOLDER = OUT / "pictures", OUT / "agent pictures"
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()


def capture(name, settle=2):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=settle)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
        try:
            capture("failure.png")
        except Exception as failure:   # noqa: BLE001 - a diagnosis never hides the error
            state["diagnosis_error"] = repr(failure)
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DECAL_PICTURES_GUI", json.dumps({"success": state["success"], "phase": state["phase"],
                                                   "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def compiled(key):
    """True once EEVEE has compiled the shaders the view needs (a new decal material compiles; until then Material
    Preview says "Preparing the preview…" and draws nothing of it). Every capture a check or a review reads waits."""
    return wait(key, lambda: not bpy.app.is_job_running('SHADER_COMPILATION'), limit=180)


def go(phase, after=.4):
    state["phase"] = phase
    return after


def in_view(call):
    area, region = view3d()
    with bpy.context.temp_override(window=window(), area=area, region=region):
        return call()


def solid():
    view3d()[0].spaces.active.shading.type = 'SOLID'


def by_title(title):
    """A picture's item id by its name, from the card's list."""
    return next((item.id for item, _mask in card().own if item.title == title), None) if card() else None


def by_name(title):
    """A picture's item id by its name, read from the file (the card is closed)."""
    from angelo_agent import decal_images
    return "image:" + bpy.data.images[title][decal_images.SOURCE]["id"]


def checks_pass(objects):
    found = [c for obj in objects for c in json.loads(obj.angelo_decal.facts or "{}").get("checks", [])]
    return bool(found) and all(c["passed"] for c in found), [c for c in found if not c["passed"]]


def footprint(obj):
    """The decal's box on screen: its centre and half its larger side, in window pixels."""
    from bpy_extras import view3d_utils
    import numpy as np
    area, region = view3d()
    matrix = np.array(obj.matrix_world)
    corners = [matrix[:3, :3] @ np.array((x, y, 0.0)) + matrix[:3, 3] for x, y in ((-.5, -.5), (.5, -.5), (.5, .5),
                                                                                  (-.5, .5))]
    points = [view3d_utils.location_3d_to_region_2d(region, region.data, corner) for corner in corners]
    window_points = [qa_hit.xy(qa_hit.RAW, region, p.x, p.y) for p in points]   # A 3D view projection: RAW.
    xs, ys = [x for x, _ in window_points], [y for _, y in window_points]
    return ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2), max(4, (max(max(xs) - min(xs), max(ys) - min(ys))) / 2)


def changed_at(before, after, obj):
    """Share of the decal's own on-screen box that changed (a small picture is small on the crate, by design)."""
    (x, y), half = footprint(obj)
    old, new = pixels_around(Path(before), x, y, half), pixels_around(after, x, y, half)
    return sum(a != b for a, b in zip(old, new)) / max(1, len(new))


def open_or_unfold(phase, then):
    """True once the Decals card is open, unfolded and drawn."""
    from angelo_agent import card_host
    if not wait(phase, lambda: card_host.is_active("decals") and card_host._active.plan is not None, limit=20):
        return False
    if card().fold.folded:
        press(*card_hit("title", "expand"))
        return False
    return then()


def tick():   # noqa: C901 - one phase per branch, in order
    from angelo_agent import card_host, decal_images, decal_tool, director, quick_connect, ui
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 480 * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            offer = ("welcome_connect", "codex_subscription")
            if not (qa_boot.started() and director.is_director(window())) or ui._authentication.running \
                    or not g.point(*offer):
                return .3
            build_scene()
            g.draw_pictures(PICTURES, AGENT_FOLDER)
            solid()
            g.click(*offer)
            return go("connected")
        if phase == "connected":
            c = g.controller()
            if not wait(phase, lambda: quick_connect.flow("codex_subscription") is None and ui.connection_available()
                        and c.selection_provider == "codex_subscription" and c.selection_models, limit=45):
                return .3
            in_view(lambda: bpy.ops.angelo.decals('INVOKE_DEFAULT'))
            return go("card")
        if phase == "card":
            if not open_or_unfold(phase, lambda: has_hit("group", "OWN")):
                return .3
            press(*card_hit("group", "OWN"))
            return go("own_empty")
        if phase == "own_empty":
            if not wait(phase, lambda: has_hit("add_pictures"), limit=10):
                return .2
            checks["your_pictures_starts_empty_with_add_pictures"] = not card().own and not has_hit("place_all")
            capture("pictures-1-empty.png")
            press(*card_hit("add_pictures"))
            return go("browser", 1.0)
        if phase == "browser":
            if not wait(phase, lambda: g.file_browser() is not None, limit=15):
                return .3
            checks["add_pictures_closes_the_card_and_opens_the_browser"] = not card_host.is_active("decals")
            g.go_to(PICTURES)
            return go("typed", .8)
        if phase == "typed":
            if not wait(phase, lambda: g.file_browser() is not None and Path(g.browser_directory()) == PICTURES,
                        limit=10):
                return .3
            g.select_all_files()
            return go("selected", .8)
        if phase == "selected":
            capture("pictures-2-browser.png")
            g.accept()
            return go("yours", 1.0)
        if phase == "yours":
            if not open_or_unfold(phase, lambda: card().group == "OWN" and len(card().own) == len(g.NAMES)
                                  and has_hit("pick")):
                return .3
            titles = sorted(item.title for item, _mask in card().own)
            checks["the_browser_adds_every_picture_and_the_card_shows_them"] = titles == sorted(g.NAMES) and \
                all(card().painters.get(item.id) is not None for item, _mask in card().own)
            checks["each_picture_marked_from_its_pixels"] = [   # Transparency used; dark marks on plain paper.
                dict(bpy.data.images[n][decal_images.SOURCE])["mask"] for n in g.NAMES[:2]] == ["ALPHA", "DARK"]
            capture("pictures-3-yours.png")
            press(*card_hit("pick", by_title("scan.jpg")))
            return go("mask_menu")
        if phase == "mask_menu":
            if not wait(phase, lambda: card().item == by_title("scan.jpg") and has_hit("mask_open"), limit=8):
                return .2
            press(*card_hit("mask_open"))
            return go("mask_pick")
        if phase == "mask_pick":
            if not wait(phase, lambda: has_hit("mask", "DARK"), limit=8):
                return .2
            capture("pictures-4-mask-menu.png")
            press(*card_hit("mask", "DARK"))
            return go("mask_chosen")
        if phase == "mask_chosen":
            if not wait(phase, lambda: decal_images.chosen(bpy.data.images["scan.jpg"])[1] == "DARK", limit=6):
                return .2
            checks["where_it_shows_is_kept_on_the_picture"] = True
            press(*card_hit("pick", by_title("badge.png")))   # Opaque and orange: the view check's clear signal.
            return go("badge_chosen")
        if phase == "badge_chosen":
            if not wait(phase, lambda: card().item == by_title("badge.png") and has_hit("place"), limit=8):
                return .2
            press(*card_hit("place"))
            return go("tool", 1.0)
        if phase == "tool":
            if not wait(phase, lambda: decal_tool.placing[0] == 1, limit=6):
                return .2
            if not compiled("tool_compiled"):
                return .5
            state["click"] = crate_point()
            state["before_shot"] = str(capture("pictures-5-tool.png", settle=64))
            move(*state["click"])
            press(*state["click"])
            return go("placed", 1.0)
        if phase == "placed":
            if not wait(phase, lambda: len(decals()) == 1, limit=10):
                return .3
            made = decals()[0]
            passed, failed = checks_pass([made])
            checks["a_click_places_the_picture_on_the_crate"] = made.angelo_decal.host.name == "Crate" and \
                made.angelo_decal.image.name == "badge.png" and made.angelo_decal.mask == "ALPHA"
            checks["the_picture_decal_passes_its_checks"] = passed
            state["measured"]["failed_checks_placed"] = failed
            key('ESC')
            return go("ended", .8)
        if phase == "ended":
            if not wait(phase, lambda: decal_tool.placing[0] == 0, limit=6):
                return .2
            if not compiled("placed_compiled"):   # The new decal's material compiles: "Preparing the preview…".
                return .5
            after = capture("pictures-6-placed.png", settle=64)   # The hand tool's outline is gone.
            changed = changed_at(state["before_shot"], after, decals()[0])
            state["measured"]["pixels_changed_at_click"] = round(changed, 4)
            checks["the_view_shows_the_picture"] = changed > 0.05
            key('Z', ctrl=True)
            return go("undone", .8)
        if phase == "undone":
            if not wait(phase, lambda: len(decals()) == 0, limit=6):
                return .3
            checks["undo_takes_the_picture_decal_away"] = True
            key('Z', ctrl=True, shift=True)
            return go("redone", .8)
        if phase == "redone":
            if not wait(phase, lambda: len(decals()) == 1, limit=6):
                return .3
            checks["redo_brings_it_back"] = decals()[0].angelo_decal.image.name == "badge.png"
            state["before_all"] = len(decals())
            solid()
            in_view(lambda: bpy.ops.angelo.decals('INVOKE_DEFAULT', start=by_name("scan.jpg")))
            return go("card_again", .6)
        if phase == "card_again":
            if not open_or_unfold(phase, lambda: has_hit("place_all")):
                return .3
            capture("pictures-7-place-all.png")
            press(*card_hit("place_all"))
            return go("all_placed", 1.0)
        if phase == "all_placed":
            if not wait(phase, lambda: len(decals()) == state["before_all"] + len(g.NAMES), limit=10):
                return .3
            passed, failed = checks_pass(decals())
            checks["place_all_puts_every_picture_on_the_crate"] = not card_host.is_active("decals") and \
                {o.angelo_decal.image.name for o in decals()} == set(g.NAMES)
            checks["place_all_keeps_each_pictures_choice"] = any(   # The scan's Dark Parts, chosen on the card.
                o.angelo_decal.image.name == "scan.jpg" and o.angelo_decal.mask == "DARK" for o in decals())
            checks["every_picture_decal_passes_its_checks"] = passed
            checks["place_all_shows_them_as_they_render"] = view3d()[0].spaces.active.shading.type == 'MATERIAL'
            state["measured"]["failed_checks_all"] = failed
            if not compiled("all_placed_compiled"):
                return .5
            capture("pictures-8-all-placed.png", settle=64)
            state["before_drop"] = len(decals())
            solid()
            crate = bpy.data.objects["Crate"]
            for obj in bpy.context.view_layer.objects:
                obj.select_set(obj == crate)
            bpy.context.view_layer.objects.active = crate
            x, y = crate_point()   # The pointer over the crate, then Blender's own file drop there.
            window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=int(x), y=int(y))
            in_view(lambda: bpy.ops.wm.drop_import_file('INVOKE_DEFAULT', directory=str(PICTURES) + os.sep,
                                                        files=[{"name": "badge.png"}, {"name": "scan.jpg"}]))
            return go("drop_card", .6)
        if phase == "drop_card":
            if not wait(phase, lambda: card_host.is_active("photo_drop") and has_hit("decal"), limit=10):
                return .2
            capture("pictures-9-drop-card.png")
            press(*card_hit("decal"))
            return go("dropped", 1.0)
        if phase == "dropped":
            if not wait(phase, lambda: len(decals()) == state["before_drop"] + 2, limit=10):
                return .3
            checks["use_as_decals_sticks_every_dropped_picture"] = not card_host.is_active("photo_drop") and \
                view3d()[0].spaces.active.shading.type == 'MATERIAL'
            if not compiled("dropped_compiled"):
                return .5
            capture("pictures-10-dropped.png", settle=64)
            fake_provider_cli.script_codex_call("decal", "angelo_execute_python", {
                "description": "Add the stamp picture and put it on the crate's front",
                "code": g.agent_code(AGENT_FOLDER)}, OUT / "fake-cli")
            fake_provider_cli.script_codex_turns(["call:decal"], OUT / "fake-cli")
            state["turns_before"] = len(g.turn_requests(OUT / "fake-cli"))
            g.send("Put my stamp picture on the crate")
            return go("script_card")
        if phase == "script_card":   # The person's Approve on the script's card.
            c, seen = g.controller(), state["measured"]
            call = next((call for call in c.pending.values() if call.name == "angelo_execute_python" and call.approval
                         and not getattr(call, "executing", False)), None)
            if call is None:
                if seen.get("script_clicks") and g.idle():
                    return go("script_ran")
                wait(phase, lambda: False, limit=60)
                return .3
            if g.point("approve", call.id) and time.monotonic() - seen.get("clicked_at", 0.0) > 4.0:
                assert seen.get("script_clicks", 0) < 3, "the script's Approve took no effect after three clicks"
                if not seen.get("script_clicks"):
                    capture("pictures-11-script-card.png")
                g.click("approve", call.id)
                seen["script_clicks"], seen["clicked_at"] = seen.get("script_clicks", 0) + 1, time.monotonic()
            return .3
        if phase == "script_ran":
            if not wait(phase, lambda: g.idle() and len(g.turn_requests(OUT / "fake-cli")) > state["turns_before"],
                        limit=60):
                return .3
            ran = g.rows("angelo_execute_python")
            state["measured"]["agent_row"] = {k: str(v)[:800] for k, v in (ran[-1] if ran else {}).items()
                                              if k in ("status", "result")}
            stamped = [o for o in decals() if o.angelo_decal.image and o.angelo_decal.image.name == g.AGENT_PICTURE]
            passed, failed = checks_pass(stamped)
            checks["the_agents_approved_script_places_a_new_picture"] = bool(ran) and \
                ran[-1].get("status") == "completed" and len(stamped) == 1 and passed
            state["measured"]["failed_checks_agent"] = failed
            if not compiled("agent_compiled"):
                return .5
            capture("pictures-12-agent.png", settle=64)
            state["phase"] = "complete"
            finish()
            return None
        raise AssertionError("Unknown phase " + phase)
    except Exception as error:   # noqa: BLE001  Any failure ends the suite with its trace in the report.
        finish(error)
        return None


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
