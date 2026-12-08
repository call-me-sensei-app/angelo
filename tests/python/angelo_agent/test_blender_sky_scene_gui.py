# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's scene data in the running app, driven as a person does (doc/angelo/sky_atmosphere.rst, "What the sky
keeps"). Review of cbb6b98cdbb, MUST-2 and MUST-3, proven through the + menu's card, the window's scene and Place
Light, with a capture at each step:

1. The person's own World (one user, no Fake User): Sky and Sun applied from the card, the file saved, the file read
   by a fresh background process (the World is on disk), opened again, Take Off from the card puts the World back
   with its own nodes.
2. Saved while the card's preview is on: opened again, the preview settles to the person's World.
3. Linked Copy, the window switched to it: Apply on the copy leaves the source's sky as it was; switched back and
   forth, each shows its own; Take Off on the copy leaves the source's. Then Full Copy, the same.
4. Place Light on the linked copy: the light lands on the pointed floor in the copy, and the source has no new light.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import time

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

product_env.clear('DISABLE_DEFAULT_CHAT')   # Director's default startup with its chat (manifest default_chat).
import qa_sky_light  # noqa: E402
import qa_waits  # noqa: E402
from qa_sky_light import (OUT, build_scene, capture, card, card_hit, checks, choose, event, floor_pixel,  # noqa: E402
                          largest_view, open_plus_row, press, reveal, started, state, wait, window)

qa_sky_light.REPORT = OUT / "sky-scene-gui.json"
COLOR, STRENGTH = (0.21, 0.32, 0.43, 1.0), 1.7
OWN = "Studio Grey"


def own_world():
    world = bpy.data.worlds.new(OWN)
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value, background.inputs["Strength"].default_value = COLOR, STRENGTH
    world.node_tree.nodes.new("ShaderNodeValue").name = "Person's Mark"
    old, bpy.context.scene.world = bpy.context.scene.world, world
    if old is not None and old.users == 0:
        bpy.data.worlds.remove(old)


def is_own(world):
    if world is None or world.name != OWN or world.node_tree is None:
        return False
    background = world.node_tree.nodes.get("Background")
    return (background is not None and "Person's Mark" in world.node_tree.nodes
            and all(abs(a - b) < 1e-6 for a, b in zip(background.inputs["Color"].default_value, COLOR))
            and abs(background.inputs["Strength"].default_value - STRENGTH) < 1e-6)


def snapshot(scene):
    from angelo_agent import sky_nodes, sky_system
    facts = sky_system.facts(scene)
    tree = scene.world.node_tree if scene.world and scene.world.node_tree else None
    node = tree.nodes.get(sky_nodes.SKY_NODE) if tree else None
    return {"world": scene.world and scene.world.name, "applied": facts["applied"],
            "sun": round(node.sun_elevation, 6) if node else None, "clouds": facts["clouds"],
            "haze": (facts["haze"] or {}).get("object"), "objects": sorted(o.name for o in scene.objects)}


def on_disk(path):
    """The saved file read by a fresh background process: is the person's World in it, with its nodes?"""
    code = ("import bpy, json; w = bpy.data.worlds.get(%r); n = w.node_tree.nodes if w and w.node_tree else {}; "
            "print('ANGELO_ON_DISK', json.dumps({'world': bool(w), 'mark': \"Person's Mark\" in n}))" % OWN)
    run = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", str(path), "--python-expr", code],
                         capture_output=True, text=True, timeout=120 * qa_waits.timeout_scale())
    line = next((ln for ln in run.stdout.splitlines() if ln.startswith("ANGELO_ON_DISK")), None)
    found = json.loads(line.split(" ", 1)[1]) if line else {}
    state["measured"].setdefault("on_disk", {})[path.name] = found
    return found.get("world") and found.get("mark")


def file_op(op, path):
    with bpy.context.temp_override(window=window()):
        getattr(bpy.ops.wm, op)(filepath=str(path))


def switch(scene):
    window().scene = scene


# -- steps: each returns True when done (the next one starts), else False (called again) -----------------------------
def booted():
    from angelo_agent import director
    import qa_boot
    if not (qa_boot.started() and director.is_director(window())):
        return False
    build_scene()
    own_world()
    state["source"] = bpy.context.scene.name
    capture("scene-0-own-world.png")
    return True


def opened(tag):
    """The + menu's Sky and Sun row, then the card open (unfolded) and laid out."""
    from angelo_agent import card_host

    def step():
        if not state.get(tag + "_clicked"):
            state[tag + "_clicked"] = wait(tag + "_plus", lambda: open_plus_row("sky"), limit=20)
            return False
        if not wait(tag + "_card", lambda: card_host.is_active("sky") and card_host._active.plan is not None):
            return False
        if card().fold.folded:   # Opened folded (it would hide the frame): a click on its title row opens it.
            presses = state.setdefault(tag + "_expand_presses", [])
            if not presses or time.monotonic() - presses[-1] > 1.5:   # Again if a press came before it was drawn.
                assert len(presses) < 4, "the folded card never opened"
                press(*card_hit("move", "expand"))
                presses.append(time.monotonic())
            return False
        return True   # Open and unfolded; Apply may lie below a short view's scroll window (``pressed`` reveals it).
    return step


def pressed(tag, action):
    """``action`` (apply, take_off) pressed once it is in view, then the card closed when it is done."""
    from angelo_agent import card_host

    def step():
        if not state.get(tag + "_pressed"):
            if not reveal((action, None)):
                return False
            press(*card_hit(action))
            state[tag + "_pressed"] = True
            return False
        if not state.get(tag + "_closed"):
            if not wait(tag + "_done", lambda: card().phase in ("done", "failed")):
                return False
            checks[tag + "_succeeds"] = card().phase == "done"
            state[tag + "_closed"] = True
        # The result moves the card to its corner: each press is aimed at the card as laid out now, again until it
        # has gone (a press at the layout before the move lands beside it).
        active = card_host._active if card_host.is_active("sky") else None
        if active is not None and active.plan is not None and time.monotonic() - state.get(tag + "_close_at", 0) > 1.0:
            if any(name in ("close", "dismiss") for _r, name, _v in active.plan.hits):
                press(*card_hit("close" if any(n == "close" for _r, n, _v in active.plan.hits) else "dismiss"))
                state[tag + "_close_at"] = time.monotonic()
                state.setdefault("close_presses", {})[tag] = state.get("close_presses", {}).get(tag, 0) + 1
        return wait(tag + "_gone", lambda: not card_host.is_active("sky"))
    return step


def chosen(tag, action, value):
    """``value`` pressed for ``action`` (clouds, haze), then the card shows it chosen: the press landed."""
    def step():
        if not state.get(tag + "_pressed"):
            state[tag + "_pressed"] = choose(action, value)
            return False
        return wait(tag, lambda: getattr(card(), action) == value)
    return step


def check(name, condition, shot=None, measure=None):
    def step():
        if measure is not None:
            state["measured"][name] = measure()
        checks[name] = bool(condition())
        if shot:
            capture(shot)
        return True
    return step


def do(action):
    def step():
        action()
        return True
    return step


def settled(tag, condition, limit=20):
    return lambda: wait(tag, condition, limit=limit)


def source():
    return bpy.data.scenes[state["source"]]


def copied(kind):
    def step():
        names = {s.name for s in bpy.data.scenes}
        switch(source())   # scene.new copies the window's own scene (ED_scene_add), not a scene override.
        with bpy.context.temp_override(window=window()):
            bpy.ops.scene.new(type=kind)
        state[kind] = next(s.name for s in bpy.data.scenes if s.name not in names)
        switch(bpy.data.scenes[state[kind]])
        state[kind + "_source_before"] = snapshot(source())
        return True
    return step


def placed_light():
    """Place Light from the + menu on the linked copy: pointer on the floor, a click keeps it."""
    def step():
        if not state.get("place_clicked"):
            state["place_clicked"] = wait("place_plus", lambda: open_plus_row("light_place"), limit=20)
            state["lights_before"] = sorted(o.name for o in source().objects if o.type == 'LIGHT')
            state["copy_lights_before"] = sorted(o.name for o in bpy.context.scene.objects if o.type == 'LIGHT')
            return False
        if "place_xy" not in state:
            state["place_xy"] = floor_pixel((2.0, -1.0, 0.0))
            event('MOUSEMOVE', *state["place_xy"], value='NOTHING')
            return False
        if not state.get("place_kept"):
            event('LEFTMOUSE', *state["place_xy"])
            event('LEFTMOUSE', *state["place_xy"], value='RELEASE')
            state["place_kept"] = True
            return False
        def ended():   # The click ended the operator itself (its modal handler gone), not only its hint card.
            running = getattr(window(), "modal_operators", None)
            return running is not None and not any(op.bl_idname == "ANGELO_OT_light_place" for op in running)
        return wait("place_done", ended)
    return step


def place_checked():
    from angelo_agent import light_system
    copy = bpy.context.scene
    lights = [o for o in copy.objects if o.type == 'LIGHT']
    facts = light_system.rig_facts(copy) if lights else []
    kept = [o.name for o in lights if o.name not in state["copy_lights_before"]]   # The light the click kept.
    state["measured"]["placed"] = {"copy": [o.name for o in lights], "kept": kept,
                                   "aim": {f.get("light"): f.get("aim_error") for f in facts}}
    return (len(kept) == 1 and abs(next((f.get("aim_error", 1.0) for f in facts if f.get("light") == kept[0]), 1.0))
            < 0.05 and sorted(o.name for o in source().objects if o.type == 'LIGHT') == state["lights_before"])


def steps():
    from angelo_agent import sky_preview, sky_system
    applied, preview = OUT / "sky-scene-applied.blend", OUT / "sky-scene-preview.blend"
    scene = lambda: bpy.context.scene   # noqa: E731
    linked = lambda: bpy.data.scenes[state["LINK_COPY"]]   # noqa: E731
    full = lambda: bpy.data.scenes[state["FULL_COPY"]]   # noqa: E731
    return [
        ("boot", booted),
        # 1. Apply, save, a fresh process reads it, open again, Take Off.
        ("a_open", opened("a")), ("a_clouds", chosen("a_clouds_set", "clouds", "SCATTERED")),
        ("a_apply", pressed("a_apply", "apply")),
        ("a_applied", check("applied_sky_replaces_the_own_world", lambda: sky_system.facts(scene())["applied"]
                            and scene().world.name != OWN, "scene-1-applied.png")),
        ("a_save", do(lambda: file_op("save_as_mainfile", applied))),
        ("a_disk", check("a_fresh_process_finds_the_own_world_in_the_file", lambda: on_disk(applied))),
        ("a_reopen", do(lambda: file_op("open_mainfile", applied))),
        ("a_reopened", settled("a_reopened", lambda: sky_system.facts(scene())["applied"] and OWN in bpy.data.worlds)),
        ("a_off_open", opened("a_off")), ("a_off", pressed("a_off", "take_off")),
        ("a_back", check("take_off_after_reopening_puts_the_own_world_back", lambda: is_own(scene().world),
                         "scene-2-taken-off-after-reopen.png")),
        # 2. Saved while the preview is on.
        ("b_open", opened("b")), ("b_haze", chosen("b_haze_set", "haze", "FOG")),
        ("b_live", settled("b_live", lambda: sky_preview.MARK in scene() and sky_system.facts(scene())["applied"]
                           and abs(((sky_system.facts(scene())["haze"] or {}).get("visibility_km") or 9.0) - 0.3)
                           < 0.05)),   # The chosen Fog itself reached it (300 m), not another haze.
        ("b_shot", check("the_preview_is_on_before_the_save", lambda: True, "scene-3-preview-on.png")),
        ("b_save", do(lambda: file_op("save_as_mainfile", preview))),
        ("b_disk", check("a_fresh_process_finds_the_own_world_saved_during_preview", lambda: on_disk(preview))),
        ("b_reopen", do(lambda: file_op("open_mainfile", preview))),
        ("b_settled", settled("b_settled", lambda: is_own(scene().world) and sky_preview.MARK not in scene())),
        ("b_back", check("a_file_saved_during_preview_opens_with_the_own_world", lambda: is_own(scene().world),
                         "scene-4-preview-file-reopened.png")),
        # 3. Linked Copy: the source with a sky, the copy applied and taken off, switching between them.
        ("c_open", opened("c")), ("c_apply", pressed("c_apply", "apply")),
        ("c_copy", copied("LINK_COPY")),
        ("c_copy_open", opened("c_copy")), ("c_copy_haze", chosen("c_copy_haze_set", "haze", "FOG")),
        ("c_copy_apply", pressed("c_copy_apply", "apply")),
        ("c_copy_shot", check("the_linked_copy_has_its_own_sky", lambda: sky_system.facts(linked())["applied"]
                              and linked().world != source().world, "scene-5-linked-copy-applied.png",
                              lambda: {"copy": snapshot(linked()), "source": snapshot(source())})),
        ("c_to_source", do(lambda: switch(source()))),
        ("c_source", check("apply_on_the_linked_copy_leaves_the_source", lambda: snapshot(source())
                           == state["LINK_COPY_source_before"], "scene-6-source-after-copy-apply.png")),
        ("c_to_copy", do(lambda: switch(linked()))),
        ("c_off_open", opened("c_off")), ("c_off", pressed("c_off", "take_off")),
        ("c_copy_back", check("take_off_on_the_linked_copy_puts_its_own_world_back",
                              lambda: is_own(linked().world), "scene-7-linked-copy-taken-off.png")),
        ("c_source_kept", check("take_off_on_the_linked_copy_leaves_the_source",
                                lambda: snapshot(source()) == state["LINK_COPY_source_before"])),
        # 4. Place Light on the linked copy.
        ("d_place", placed_light()),
        ("d_placed", settled("d_placed", place_checked, limit=10)),
        ("d_check", check("place_light_on_the_copy_lights_only_the_copy", place_checked, "scene-8-place-light-copy.png",
                          lambda: state["measured"].get("placed"))),
        # 3b. Full Copy of the source (its sky on): the copy applied and taken off.
        ("e_to_source", do(lambda: switch(source()))),
        ("e_copy", copied("FULL_COPY")),
        ("e_open", opened("e")), ("e_clouds", chosen("e_clouds_set", "clouds", "OVERCAST")),
        ("e_apply", pressed("e_apply", "apply")),
        ("e_off_open", opened("e_off")), ("e_off", pressed("e_off", "take_off")),
        ("e_copy_back", check("take_off_on_the_full_copy_puts_its_own_world_back", lambda: is_own(full().world),
                              "scene-9-full-copy-taken-off.png")),
        ("e_to_source_again", do(lambda: switch(source()))),
        ("e_source", check("the_full_copy_left_the_source", lambda: snapshot(source())
                           == state["FULL_COPY_source_before"], "scene-10-source-at-the-end.png")),
    ]


STEPS = []


def tick():
    try:
        assert time.monotonic() - started < 600 * qa_waits.timeout_scale(), "Suite timed out"
        if not STEPS:
            STEPS.extend(steps())
        index = state.setdefault("step", 0)
        name, step = STEPS[index]
        state["phase"] = name
        if step():
            state["step"] = index + 1
            if state["step"] == len(STEPS):
                state["phase"] = "complete"
                qa_sky_light.finish()
                return None
            return 1.0 if name.endswith(("reopen", "_save")) else .5
        return .3
    except Exception as error:   # noqa: BLE001  Recorded, then the app quits.
        qa_sky_light.finish(error)
        return None


import qa_input  # noqa: E402
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5, persistent=True)   # Survives the file loads.
