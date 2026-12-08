# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun's Weather, Star and Key at Frame in the running app, driven as a person does.

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. Checked against doc/angelo/sky_atmosphere.rst ("The card", "Looks", "The star", "Keys"): the chat bar's +
menu opens the Sky and Sun card; Weather > Partly Cloudy and Star > Red Dwarf are picked from their lists and shown
live (the scene's star at 3,200 K, its clouds the look's); Key at Frame keys that sky at frame 1. At frame 120 the
card opens again on the keyed sky (its keys named, Key at Frame the primary action); Storm and the Sun are picked and
keyed there. The sky then changes over the frames: the World's star and cloud cover are keyed at both frames, and the
camera view at frame 1 is redder than at frame 120 (vision, measured on screenshots). Screenshots at each step are the
GUI proof.

Run through ``run_native_suites.py --gui --include test_blender_sky_star_keys_card``; check
``sky-star-keys-card.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import time

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

product_env.clear('DISABLE_DEFAULT_CHAT')   # Director's default startup with its chat (manifest default_chat).
import qa_sky_light as qa  # noqa: E402  The Sky card suite's helpers.
import qa_waits  # noqa: E402

qa.REPORT = qa.OUT / "sky-star-keys-card.json"
state, checks = qa.state, qa.checks


def red_share(path):
    """Mean red over blue of the 3D View in a screenshot (the camera view under the sky)."""
    pixels = qa.view3d_pixels(path)
    red = sum(p[0] for p in pixels) / len(pixels)
    blue = sum(p[2] for p in pixels) / len(pixels)
    return red / max(blue, 1e-6)


def pick(open_action, action, value):
    """One step towards ``value`` of a card list: True once its option was pressed. A press that opened nothing
    within 1.5 s (it did not land: the card was still laying out the list just closed) is pressed again, as ``closed``
    does for Close (native round n4: Star stayed shut and the suite timed out waiting)."""
    shown = qa.card()
    is_open = getattr(shown, open_action.replace("_open", "") + "_open")
    if not is_open:
        if not qa.reveal((open_action, None)):
            return False
        pressed = state.setdefault("open_pressed", {}).get(open_action)
        if state.get("opening") != open_action or pressed is None or time.monotonic() - pressed > 1.5:
            qa.press(*qa.card_hit(open_action))
            state["opening"] = open_action
            state["open_pressed"][open_action] = time.monotonic()
        return False
    try:   # A list taller than a narrow view scrolls in its own box: turned to the option first, as a person does.
        if not qa.reveal((action, value)):
            return False
        qa.press(*qa.card_hit(action, value))
    except AssertionError:
        return False   # Open, not laid out yet.
    state.pop("opening", None)
    state.get("open_pressed", {}).pop(open_action, None)
    return True


def open_card(next_phase):
    from angelo_agent import card_host
    if not qa.wait("plus_" + next_phase, lambda: qa.open_plus_row("sky"), limit=20):
        return False
    state["phase"] = next_phase
    return card_host is not None


def opened(phase):
    """The card is open, unfolded and laid out: once seen so in ``phase``, it stays so. A list opened next may cover
    its own control in a short view (the kit keeps a list taller than the room on either side inside the region, over
    its control), whose hit the panel then hides: the narrow run waited on that hit for good."""
    from angelo_agent import card_host
    if state.get("laid_out") == phase:
        return True
    if not qa.wait(phase, lambda: card_host.is_active("sky") and card_host._active.plan is not None):
        return False
    if qa.card().fold.folded:
        if state.get("unfolding") != phase:
            qa.press(*qa.card_hit("move", "expand"))
            state["unfolding"] = phase
        return False
    if "look_open" not in [name for _r, name, _v in card_host._active.plan.hits]:
        return False
    state["laid_out"] = phase
    return True


def closed(phase, then):
    """Close the result card and wait until it is gone (pressing again if a press did not land), then ``then``."""
    from angelo_agent import card_host
    if card_host.is_active("sky"):
        last = state.setdefault("close_pressed", {}).get(phase, 0.0)
        if time.monotonic() - last > 1.5:
            qa.press(*qa.card_hit("close"))
            state["close_pressed"][phase] = time.monotonic()
        assert qa.wait(phase + "_close", lambda: False, limit=20) is False
        return False
    then()
    return True


def tick():
    from angelo_agent import director, sky_system
    phase = state["phase"]
    scene = bpy.context.scene
    try:
        assert time.monotonic() - qa.started < 420 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa.qa_boot.started() and director.is_director(qa.window())):
                return .3
            qa.build_scene()
            scene.frame_set(1)
            state["phase"] = "plus_1"
            return 1.0
        if phase == "plus_1":
            return .8 if open_card("card_1") else .4
        if phase == "card_1":
            if not opened(phase):
                return .3
            if not pick("look_open", "look", "PARTLY_CLOUDY"):
                return .4
            state["phase"] = "star_1"
            return .4
        if phase == "star_1":
            if not pick("star_open", "star", "RED_DWARF"):
                return .4
            state["phase"] = "live_1"
            return .4
        if phase == "live_1":
            if not qa.wait(phase, lambda: sky_system.facts(scene).get("star_temperature") == 3200.0, limit=10):
                return .2
            facts = sky_system.facts(scene)
            checks["red_dwarf_and_look_shown_live"] = qa.card().phase == "compose" and abs(
                facts["clouds"] - 3.5 / 8) < 1e-3
            qa.capture("keys-1-red-dwarf-live.png")
            if not qa.reveal(("key", None)):
                return .2
            qa.press(*qa.card_hit("key"))
            state["phase"] = "keyed_1"
            return .8
        if phase == "keyed_1":
            if not qa.wait(phase, lambda: qa.card().phase in ("done", "failed")):
                return .2
            request = sky_system.state(scene).get("request") or {}
            checks["key_at_frame_1"] = qa.card().phase == "done" and [k.get("frame") for k in
                                                                       request.get("keys", ())] == [1]
            state["phase"] = "closing_1"
            return .3
        if phase == "closing_1":
            if not closed(phase, lambda: scene.frame_set(120)):
                return .3
            state["phase"] = "plus_120"
            return .8
        if phase == "plus_120":
            return .8 if open_card("card_120") else .4
        if phase == "card_120":
            if not opened(phase):
                return .3
            shown = qa.card()
            checks["reopens_on_the_keyed_sky"] = shown.keyed_frames == (1,) and shown.star == "RED_DWARF" \
                and shown.look == "PARTLY_CLOUDY"
            qa.capture("keys-2-reopened.png")
            if not pick("look_open", "look", "STORM"):
                return .4
            state["phase"] = "star_120"
            return .4
        if phase == "star_120":
            if not pick("star_open", "star", "SUN"):
                return .4
            state["phase"] = "key_120"
            return 1.0   # The preview of the keys with this one.
        if phase == "key_120":
            if not qa.reveal(("key", None)):
                return .2
            qa.press(*qa.card_hit("key"))
            state["phase"] = "keyed_120"
            return .8
        if phase == "keyed_120":
            if not qa.wait(phase, lambda: qa.card().phase in ("done", "failed")):
                return .2
            request = sky_system.state(scene).get("request") or {}
            checks["key_at_frame_120"] = [k.get("frame") for k in request.get("keys", ())] == [1, 120]
            facts = sky_system.facts(scene)
            state["measured"]["keys"] = facts.get("keys")
            state["phase"] = "closing_120"
            return .3
        if phase == "closing_120":
            if not closed(phase, lambda: scene.frame_set(1)):
                return .3
            state["phase"] = "frame_1"
            return 1.5
        if phase == "frame_1":
            facts = sky_system.facts(scene)
            state["measured"]["frame_1"] = {k: facts.get(k) for k in ("star_temperature", "clouds")}
            state["red_1"] = red_share(qa.capture("keys-3-frame-1.png"))
            scene.frame_set(120)
            state["phase"] = "frame_120"
            return 1.5
        if phase == "frame_120":
            facts = sky_system.facts(scene)
            state["measured"]["frame_120"] = {k: facts.get(k) for k in ("star_temperature", "clouds")}
            state["red_120"] = red_share(qa.capture("keys-4-frame-120.png"))
            one, last = state["measured"]["frame_1"], state["measured"]["frame_120"]
            checks["star_keyed_over_the_frames"] = one["star_temperature"] == 3200.0 \
                and last["star_temperature"] == 5772.0
            checks["clouds_keyed_over_the_frames"] = abs(one["clouds"] - 3.5 / 8) < 1e-3 \
                and abs(last["clouds"] - 1.0) < 1e-3
            state["measured"]["red_over_blue"] = {"frame_1": state["red_1"], "frame_120": state["red_120"]}
            checks["frame_1_is_redder_than_frame_120"] = state["red_1"] > state["red_120"] * 1.05
            state["phase"] = "complete"
            qa.finish()
            return None
    except Exception as error:
        state["stalled_on"] = stalled_on()   # What the card held when it stopped: the step's own evidence.
        qa.finish(error)
        return None
    return .2


def _host_region(active):
    """The size of the view the card is drawn in, read from its host's area (a Plan holds no region)."""
    import bpy
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.session_uid == getattr(active, "area", None):
                return [[r.width, r.height] for r in area.regions if r.type == 'WINDOW']
    return []


def stalled_on():
    """The card as the last step saw it: its open lists (their actions, first row, view height and placed panel), its
    scroll boxes, the hits of the list it waited on, and a screenshot, so a stall says what it looked for."""
    from angelo_agent import card_host
    try:
        active = card_host._active
        plan = active.plan if active is not None else None
        if plan is None:
            return {"card": None}
        lists = [{k: op[3].get(k) for k in ("action", "list", "first", "region_h", "flip", "opener")}
                 | {"anchor": [round(v, 1) for v in op[2]], "count": len(op[3].get("options") or ())}
                 for op in plan.ops if op[0] == "kit" and op[1] == "select_popover"]
        waiting = state.get("opening", "").replace("_open", "")
        found = {"lists": lists, "scroll": {k: {kk: v.get(kk) for kk in ("rect", "content", "visible", "offset")}
                                            for k, v in plan.scroll.items()},
                 "hits": [(name, value, [round(c, 1) for c in rect]) for rect, name, value in plan.hits
                          if name == waiting], "region": _host_region(active)}
        qa.capture("stalled-%s.png" % state.get("phase"))
        return found
    except Exception as failure:   # noqa: BLE001 - the evidence is best effort; the stall is reported anyway.
        return {"evidence_failed": repr(failure)}


import qa_input  # noqa: E402
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
