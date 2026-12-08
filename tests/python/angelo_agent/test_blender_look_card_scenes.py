# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cards change only the scene they were opened for (card_scene), in the running app with two main windows on
different scenes. Real default startup and real clicks (``Window.event_simulate``); no account or network.

The first main window shows "Other shot" (its own camera and NOIR look); a second main window shows the shot.

1. Camera Look opened in the second window shows there; Apply puts the look on the shot; the other scene is untouched.
2. Take Off: in a window switched to the other scene it refuses, naming the shot, both looks stay, and a real click on
   Close closes the card; after a real Undo (the app's undo operator in the card's window) the camera's move is undone,
   and Take Off (on the same card when the Undo kept it open) removes the shot's look only.
   ``ANGELO_QA_NEGATIVE=keystroke_undo`` runs the old step (Ctrl+Z into the modal card, which takes it): the revert
   check fails.
3. Apply in a switched window refuses and changes nothing.
4. A renamed camera is followed (the card shows the new name, Apply works); a camera removed from the shot refuses.
5. Light list in one window switched to the other scene keeps listing and adjusting the shot's own lights (picking,
   On/Off), never the other scene's, names the shot in its subtitle and draws no highlight from it.
6. Sky opened in the second window shows there and applies to the shot only.
7. A decal on a mesh only in the shot goes into the shot, though the context's scene is the other one.
8. A card bound to a scene no window shows waits, shows when a window switches back to it, and leaves the queue (it
   can never show) once that scene is deleted; Apply on a card whose scene was deleted says so.

Run through ``run_native_suites.py --gui --include test_blender_look_card_scenes``; check ``look-card-scenes.json``.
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

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402  (window pixels of a surface's points: scale and right to left)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-look-card-scenes-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "look-card-scenes.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
started = time.monotonic()


def windows():
    return list(bpy.context.window_manager.windows)


def views(win):
    return [a for a in win.screen.areas if a.type == 'VIEW_3D']


def capture(name, win):
    path = OUT / name
    with bpy.context.temp_override(window=win):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_LOOK_CARD_SCENES", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def host():
    from angelo_agent import card_host
    return card_host


def card():
    return host().active_card()


def card_window():
    active = host()._active
    return next((w for w in windows() if active and w.session_uid == active.window), None)


def click(action, value=None):
    """A real click on the visible card's ``action`` (and ``value``), in the window the card shows in."""
    import qa_input
    active, win = host()._active, card_window()
    area = next(a for a in win.screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    rect = next((r for r, name, found in reversed(active.plan.hits)
                 if name == action and (value is None or found == value)), None)
    if rect is None:
        raise AssertionError("No %s %s on the card" % (action, value))
    qa_input.press(win, *qa_hit.point(qa_hit.PIXELS, region, rect))


def invoke(win, operator):
    area = max(views(win), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        operator('INVOKE_DEFAULT')


def facts(scene):
    """What Camera Look writes in ``scene``: its look node count, its stored look and its camera's bokeh."""
    from angelo_agent import look_nodes, look_system
    group, camera = scene.compositing_node_group, scene.camera
    return {"looks": 0 if group is None else sum(1 for n in group.nodes if n.name == look_nodes.NODE_NAME),
            "state": scene.get(look_system.STATE), "camera": camera.name if camera else None,
            "bokeh": (camera.data.dof.aperture_blades, round(camera.data.dof.aperture_ratio, 4)) if camera else None}


def make_camera(scene, name):
    camera = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene.collection.objects.link(camera)
    scene.camera = camera
    return camera


def make_light(scene, name):
    light = bpy.data.objects.new(name, bpy.data.lights.new(name, "POINT"))
    scene.collection.objects.link(light)
    return light


def said(module, name, **fields):
    """The refusal ``module.name`` as the card says it, or None on a build without it (a negative control's run:
    the check then fails instead of the suite stopping at an import)."""
    import importlib
    from angelo_agent import ui_text
    try:
        template = getattr(importlib.import_module("angelo_agent." + module), name)
    except (ImportError, AttributeError):
        return None
    return ui_text.iface_(template, **fields)


def until(condition, limit=30):
    """Yield until ``condition()``; a timeout raises."""
    since = time.monotonic()
    while not condition():
        if time.monotonic() - since > limit * qa_waits.timeout_scale():
            raise AssertionError("Timed out in " + state["phase"])
        yield .2


def shown(kind):
    return lambda: host().is_active(kind) and host()._active.plan is not None


def closed(kind):
    return lambda: not host().is_active(kind)


def steps():
    from angelo_agent import director, look_system
    state["phase"] = "boot"
    yield from until(lambda: qa_boot.started() and director.is_director(windows()[0]), 60)
    shot = windows()[0].scene
    make_camera(shot, "Shot camera")
    make_light(shot, "Shot key")
    other = bpy.data.scenes.new("Other shot")
    look_system.apply(other, make_camera(other, "Other camera"), "NOIR")   # Its own look, for Take Off.
    make_light(other, "Other key")
    shot_name, other_name = shot.name, other.name
    with bpy.context.temp_override(window=windows()[0]):
        bpy.ops.wm.window_new_main()
    yield from until(lambda: len(windows()) >= 2 and views(windows()[-1]))
    first, second = windows()[0], windows()[-1]
    first.scene, second.scene = bpy.data.scenes[other_name], bpy.data.scenes[shot_name]
    yield .5

    def scenes():
        return bpy.data.scenes[shot_name], bpy.data.scenes[other_name]

    state["phase"] = "apply"
    shot, other = scenes()
    before_other = facts(other)
    invoke(second, bpy.ops.angelo.camera_look)
    yield from until(shown("camera_look"))
    checks["the_card_shows_in_the_window_it_was_opened_in"] = card_window() == second
    capture("scenes-1-card.png", card_window())
    click("apply")
    yield from until(lambda: card().phase == "done" or bool(card().error))
    details["applied"] = {"shot": facts(shot), "other": facts(other), "error": card().error}
    checks["apply_puts_the_look_on_the_shot"] = facts(shot)["looks"] == 1 and facts(shot)["state"] is not None
    checks["the_other_scene_is_untouched"] = facts(other) == before_other
    host().close("closed")
    yield from until(closed("camera_look"))

    state["phase"] = "take_off_switched"
    look_system.apply(shot, shot.camera, "VINTAGE")   # A look to take off, whatever Apply did above.
    invoke(second, bpy.ops.angelo.camera_look)
    yield from until(shown("camera_look"))
    before = (facts(shot), facts(other))
    second.scene = other   # No window shows the shot now.
    yield .3
    click("take_off")
    yield .6
    wanted = said("card_scene", "SCENE_CHANGED", scene=shot.name)
    details["take_off_switched"] = {"error": card().error, "wanted": wanted, "shot": facts(shot), "other": facts(other)}
    checks["take_off_in_a_switched_window_refuses"] = card().error == wanted
    checks["take_off_in_a_switched_window_changes_nothing"] = (facts(shot), facts(other)) == before
    capture("scenes-2-refused.png", card_window())
    click("close")   # A real click on Close after a refusal closes it.
    yield from until(closed("camera_look"), 10)
    checks["close_by_a_click_after_a_refusal"] = True
    second.scene = shot
    yield .3

    state["phase"] = "undo_then_take_off"
    invoke(second, bpy.ops.angelo.camera_look)
    yield from until(shown("camera_look"))
    camera_name, was = shot.camera.name, shot.camera.location.x
    area = max(views(second), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=second, area=area, region=region):
        bpy.ops.ed.undo_push(message="Before the move")
        bpy.data.objects[camera_name].location.x += 1.0
        bpy.ops.ed.undo_push(message="Move the camera")
    yield .3
    moved = bpy.data.objects[camera_name].location.x
    opened = card()
    if os.environ.get("ANGELO_QA_NEGATIVE") == "keystroke_undo":   # The old step: a key the modal card swallows.
        for value in ('PRESS', 'RELEASE'):
            second.event_simulate(type='Z', value=value, ctrl=True, x=area.x + area.width // 2, y=area.y + 20)
    else:   # A real Undo: the app's own operator in the window the card shows in (its keys are the card's).
        with bpy.context.temp_override(window=second, area=area, region=region):
            bpy.ops.ed.undo()
    yield 1.0
    shot, other = scenes()
    other_before = facts(other)
    reverted = bpy.data.objects[camera_name].location.x
    same = host().is_active("camera_look") and card() is opened
    details["undo"] = {"was": was, "moved": moved, "after_undo": reverted, "same_card_open": same}
    checks["undo_reverts_the_camera_move"] = abs(moved - was - 1.0) < 1e-4 and abs(reverted - was) < 1e-4
    if not same:   # An Undo may close a card: open it again (the check above still says whether it undid).
        invoke(second, bpy.ops.angelo.camera_look)
        yield from until(shown("camera_look"))
    click("take_off")
    yield from until(lambda: card().phase == "done" or bool(card().error))
    details["taken_off"] = {"shot": facts(shot), "other": facts(other), "error": card().error}
    checks["take_off_after_undo_removes_the_shots_look"] = facts(shot)["looks"] == 0 and facts(shot)["state"] is None
    checks["take_off_leaves_the_other_scenes_look"] = facts(other) == other_before and facts(other)["looks"] == 1
    host().close("closed")
    yield from until(closed("camera_look"))

    state["phase"] = "apply_switched"
    invoke(second, bpy.ops.angelo.camera_look)
    yield from until(shown("camera_look"))
    before = (facts(shot), facts(other))
    second.scene = other
    yield .3
    click("apply")
    yield .6
    details["apply_switched"] = {"error": card().error}
    checks["apply_in_a_switched_window_refuses"] = card().error == said("card_scene", "SCENE_CHANGED", scene=shot.name)
    checks["apply_in_a_switched_window_changes_nothing"] = (facts(shot), facts(other)) == before
    host().close("closed")
    second.scene = shot
    yield from until(closed("camera_look"))

    state["phase"] = "camera_renamed"
    invoke(second, bpy.ops.angelo.camera_look)
    yield from until(shown("camera_look"))
    shot.camera.name = "Renamed camera"
    yield .6
    shown_name = card().camera
    click("apply")
    yield from until(lambda: card().phase == "done" or bool(card().error))
    details["renamed"] = {"shown": shown_name, "error": card().error, "shot": facts(shot)}
    checks["a_renamed_camera_is_followed"] = shown_name == "Renamed camera" and not card().error \
        and facts(shot)["looks"] == 1
    host().close("closed")
    yield from until(closed("camera_look"))
    invoke(second, bpy.ops.angelo.camera_look)
    yield from until(shown("camera_look"))
    camera = shot.camera
    shot.collection.objects.unlink(camera)   # No longer in the shot (still in the file).
    before = (facts(shot), facts(other))
    click("apply")
    yield .6
    details["camera_unlinked"] = {"error": card().error}
    checks["a_camera_no_longer_in_the_shot_refuses"] = card().error == said("look_card", "CAMERA_GONE")
    checks["a_camera_no_longer_in_the_shot_changes_nothing"] = (facts(shot), facts(other)) == before
    shot.collection.objects.link(camera)
    host().close("closed")
    yield from until(closed("camera_look"))

    # Both at once: the camera leaves the shot (still in the other shot) and the card's window switches to the other
    # shot. The refusal names the shot it was opened for, never only "reopen the card" (review-tk-lookorder MUST).
    state["phase"] = "camera_left_and_switched"
    invoke(second, bpy.ops.angelo.camera_look)
    yield from until(shown("camera_look"))
    camera = shot.camera
    other.collection.objects.link(camera)
    shot.collection.objects.unlink(camera)
    before = (facts(shot), facts(other))
    second.scene = other
    yield .3
    click("apply")
    yield .6
    details["camera_left_and_switched"] = {"error": card().error}
    from angelo_agent import card_scene, ui_text   # said() takes its own name: build the sentence directly.
    checks["a_switch_with_the_camera_gone_names_the_shot"] = card().error == ui_text.iface_(
        card_scene.NOT_IN_SCENE, name=camera.name, scene=shot.name)
    checks["a_switch_with_the_camera_gone_changes_nothing"] = (facts(shot), facts(other)) == before
    host().close("closed")
    second.scene = shot
    shot.collection.objects.link(camera)
    other.collection.objects.unlink(camera)
    yield from until(closed("camera_look"))

    yield from section("light_list", lambda: light_list(second, *scenes()))
    yield from section("sky", lambda: sky(second, *scenes()))
    decal(first, *scenes())
    yield from section("queued", lambda: queued_and_gone(second, scenes()[0]))
    state["phase"] = "complete"


def section(name, run):
    """One section; a control it can't find (a build without the fix: the card shows elsewhere) fails that section's
    own check and closes its card, and the next section still runs."""
    try:
        yield from run()
    except Exception as error:   # Any stop fails the section's own check (the suite's success needs every check).
        checks[name + "_ran"] = False
        details[name + "_stopped"] = str(error)
        if host().active_card() is not None:
            host().close("closed")
        yield .5


def light_list(win, shot, other):
    """One window switched to the other scene: the list keeps listing and adjusting the shot's own lights."""
    from angelo_agent import light_system
    state["phase"] = "light_list"
    invoke(win, bpy.ops.angelo.light_list)
    yield from until(shown("light_list"))
    click("pick", "Shot key")
    yield .5
    win.scene = other
    yield .5
    names = [row["name"] for row in card()._rows()]
    named = getattr(card(), "_elsewhere", lambda: None)()   # The subtitle's scene while the window shows another.
    highlight = getattr(card(), "body", None)               # The picked light's highlight: none from another scene.
    capture("scenes-3-lights-elsewhere.png", card_window())
    click("state", "OFF")
    yield .6
    shot_on = next(row["on"] for row in light_system.lights(shot) if row["name"] == "Shot key")
    other_on = next(row["on"] for row in light_system.lights(other) if row["name"] == "Other key")
    details["light_list"] = {"listed": names, "shot_on": shot_on, "other_on": other_on, "error": card().error}
    checks["light_list_keeps_its_scene_after_a_switch"] = "Shot key" in names and "Other key" not in names
    checks["light_list_adjusts_its_own_scene"] = shot_on is False and other_on is True and not card().error
    details["light_list"].update(named=named, highlight=bool(highlight))
    checks["light_list_names_its_scene_when_the_window_shows_another"] = named == shot.name
    checks["light_list_draws_no_highlight_from_another_scene"] = not highlight
    host().close("closed")
    win.scene = shot
    yield from until(closed("light_list"))


def sky(win, shot, other):
    """Sky opened in the second window shows there and applies to the shot only."""
    from angelo_agent import sky_system
    state["phase"] = "sky"
    other_world = other.world.name if other.world else None
    invoke(win, bpy.ops.angelo.sky)
    yield from until(shown("sky"))
    checks["sky_shows_in_the_window_it_was_opened_in"] = card_window() == win
    click("apply")
    yield from until(lambda: card().phase == "done" or bool(card().error))
    details["sky"] = {"shot": sky_system.facts(shot)["applied"], "other": sky_system.facts(other)["applied"],
                      "other_world": (other_world, other.world.name if other.world else None), "error": card().error}
    checks["sky_applies_to_its_own_scene_only"] = bool(sky_system.facts(shot)["applied"]) and \
        not sky_system.facts(other)["applied"] and (other.world.name if other.world else None) == other_world
    host().close("closed")
    yield from until(closed("sky"))


def decal(win, shot, other):
    """A decal's collection is its mesh's scene's, though the context's scene is the other one."""
    from angelo_agent import decal as decal_module
    state["phase"] = "decal"
    mesh = bpy.data.objects.new("Decal host", bpy.data.meshes.new("Decal host"))
    shot.collection.objects.link(mesh)
    try:
        from angelo_agent import decal_collection
        where = decal_collection.where
    except ImportError:   # A build before decal_collection: decal's own fallback.
        where = getattr(decal_module, "_collection")
    with bpy.context.temp_override(window=win):   # Its scene is the other shot.
        target = where(mesh)
    in_shot = target == shot.collection or target.name in {c.name for c in shot.collection.children_recursive}
    details["decal"] = {"collection": target.name, "context_scene": win.scene.name}
    checks["a_decal_goes_into_its_meshs_scene"] = in_shot and target != other.collection


def queued_and_gone(win, shot):
    """A card bound to a scene no window shows waits, shows on switch back, and leaves the queue once deleted."""
    from angelo_agent import live_target, look_card
    state["phase"] = "queued"
    spare = bpy.data.scenes.new("Spare shot")
    make_camera(spare, "Spare camera")

    def request():
        held = look_card.LookCard("Spare camera", camera_uid=spare.camera.session_uid)
        held.opened_scene = live_target.scene_ref(spare)
        with bpy.context.temp_override(window=win):
            host().request(held)
            host().pump(lambda: True)

    request()
    yield .5
    checks["a_card_for_a_scene_no_window_shows_waits"] = not host().is_active("camera_look") and \
        bool(host().queued("camera_look"))
    win.scene = spare
    yield .3
    with bpy.context.temp_override(window=win):
        host().pump(lambda: True)
    yield from until(shown("camera_look"), 10)
    checks["it_shows_when_the_window_switches_back"] = card_window() == win
    win.scene = shot
    yield .3
    bpy.data.scenes.remove(spare)
    yield .3
    click("apply")
    yield .6
    details["gone"] = {"error": card().error}
    checks["apply_on_a_deleted_scene_says_so"] = card().error == said("card_scene", "SCENE_GONE")
    host().close("closed")
    yield from until(closed("camera_look"))
    spare = bpy.data.scenes.new("Spare shot")
    make_camera(spare, "Spare camera")
    request()
    yield .3
    bpy.data.scenes.remove(spare)
    with bpy.context.temp_override(window=win):
        host().pump(lambda: True)
    yield .3
    checks["a_card_whose_scene_is_deleted_leaves_the_queue"] = not host().queued("camera_look")


RUN = steps()


def tick():
    try:
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out"
        return next(RUN)
    except StopIteration:
        finish()
        return None
    except Exception as error:
        finish(error)
        return None


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
