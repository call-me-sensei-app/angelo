# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sky and Sun, Place Light and the Lights card in the running app, driven as a person does.

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. Checked against doc/angelo/sky_atmosphere.rst and doc/angelo/light_tools.rst: the chat bar's + menu
Render group's Sky and Sun row opens the card; Scattered clouds and Light Haze show on the scene while the card is open
(the live preview, its latency measured), and Apply keeps them (its World, the sun where the card said, clouds, the haze
layer) and the camera view changes; the card opened again offers Take Off, and a change there closed with Cancel puts
the applied sky back. Clouds and Haze are pressed as segments or, where a label would not fit, through their list.
The + menu's Place Light row starts the tool: the pointer over the floor places a new light aimed at
the point under it, the wheel moves it nearer while keeping the light on the point (inverse square), a click keeps it.
Placing leaves no stock redo panel (the cards adjust it). The Lights card lists it, and Solo leaves it the only light
on. One Undo takes the solo back. Screenshots at each step
are the GUI proof (Director, the default view, its camera view).

Run through ``run_native_suites.py --gui --include test_blender_sky_light_card``; check ``sky-light-card.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import time
from pathlib import Path

import bpy
from mathutils import Vector

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

product_env.clear('DISABLE_DEFAULT_CHAT')   # Director's default startup with its chat (manifest default_chat).
import qa_boot  # noqa: E402
import qa_look  # noqa: E402
import qa_waits  # noqa: E402
# The suite's state and helpers (split by the 500-line rule), each by name.
from qa_sky_light import (LANGUAGE, build_scene, capture, card, card_hit, checks, choose, event, finish,  # noqa: E402
                          floor_pixel, hidden_share, keeps_clear, largest_view, open_plus_row, press, qa_hit_names,
                          reveal, started, state, view3d_pixels, wait, whole_on_card, window)


def tick():
    from angelo_agent import card_host, director, light_system, sky_system
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            if LANGUAGE:   # Arabic: every card mirrors; the scene does not.
                qa_look.apply(language=LANGUAGE)
            build_scene()
            state["world_before"] = bpy.context.scene.world.name if bpy.context.scene.world else None
            state["phase"] = "before"
            return 1.0
        if phase == "before":   # The view before any sky: the card's live preview changes it as soon as it opens.
            state["before_shot"] = str(capture("sky-0-before.png"))
            state["phase"] = "plus_sky"
            return .3
        if phase == "plus_sky":
            if not wait(phase, lambda: open_plus_row("sky"), limit=20):
                return .4
            state["phase"] = "sky_card"
            return .8
        if phase == "sky_card":
            if not wait(phase, lambda: card_host.is_active("sky") and card_host._active.plan is not None):
                return .2
            if "sky_opened_folded" not in state:   # CK-1 (card_fold): where open it would hide the frame, folded.
                folded = state["sky_opened_folded"] = bool(card().fold.folded)
                checks["the_sky_card_is_modal_only_open"] = card().modal is not folded
                if folded and card().frame:
                    keeps_clear("sky_card_folded_keeps_clear_of_the_camera_frame", card().frame)
                if folded:
                    capture("sky-0-folded.png")
                    press(*card_hit("move", "expand"))   # A click on the folded title row opens it.
                    return .4
            if state["sky_opened_folded"] and "sky_peek" not in state:
                # Opened, and laid out open again (its plan has Apply): a plan read before that is the folded one.
                if not wait("sky_unfold", lambda: card().fold.folded is False and "place" in qa_hit_names("field"),
                            limit=5):
                    return .2
                from angelo_agent import card_keep_clear as keep
                share = hidden_share(card().frame)[0] if card().frame else 0.0
                state["sky_peek"] = card_host._active.plan.peek is not None
                checks["the_folded_title_row_opens_the_card"] = True
                checks["open_over_the_frame_the_card_peeks"] = state["sky_peek"] is (share > keep.COVER_LIMIT)
            if not choose("clouds", "SCATTERED"):
                return .4
            state["phase"] = "sky_haze"
            return .4
        if phase == "sky_haze":
            if not choose("haze", "LIGHT"):
                return .4
            state["phase"] = "sky_live"
            return .4
        if phase == "sky_live":
            from angelo_agent import sky_preview
            live = sky_system.state(bpy.context.scene).get("request") or {}
            shown = card()
            state["measured"]["sky_live_card"] = {   # What the card had, if the preview never came.
                "clouds": shown.clouds, "haze": shown.haze, "open": shown.open_choice, "date": shown.date.text,
                "request": shown.preview_request(), "error": shown.error, "preview": shown.preview()}
            if not wait(phase, lambda: (sky_system.state(bpy.context.scene).get("request") or {}).get("haze")
                        == "LIGHT", limit=10):
                return .2
            checks["the_sky_shows_while_the_card_is_open"] = card().phase == "compose" and \
                live.get("clouds") == "SCATTERED"
            state["measured"]["sky_preview_latency"] = sky_preview.stats(card().live)
            state["phase"] = "sky_apply"
            return 1.0   # The preview's first frames.
        if phase == "sky_apply":
            state["measured"]["sky_preview"] = card().preview()[0]
            if card().frame:   # The camera view: the card keeps clear of its frame.
                from angelo_agent import card_fold
                keeps_clear("sky_card_keeps_clear_of_the_camera_frame", card().frame)
                hidden = state["measured"]["sky_card_keeps_clear_of_the_camera_frame"]["hidden"]
                checks["it_opened_folded_exactly_when_open_it_hides_too_much_of_the_frame"] = \
                    state["sky_opened_folded"] is (hidden > card_fold.FOLD_SHARE)
            capture("sky-1-card.png")
            if not reveal(("through", None)):
                return .2
            state["through_at"] = card_host._active.plan.card
            press(*card_hit("through"))
            state["phase"] = "sky_through"
            return .4
        if phase == "sky_through":
            # The Until list appears once the toggle is on and the card is laid out again; in a short view it can lie
            # below the scroll window, its hits cut there, so the toggle's own state says the press landed and
            # ``reveal`` scrolls to the list. A press that did not land is recorded with where the card was then and
            # now (a card that moved under the pointer), and repeated.
            if card().through and not (qa_hit_names("until_open") or card_host._active.plan.scroll):
                return .2   # On, not laid out again yet: neither its list's select nor a window to scroll to it.
            if not card().through:
                if time.monotonic() - state.setdefault("through_wait", time.monotonic()) < 2.0:
                    return .2
                state["measured"].setdefault("missed_presses", []).append(
                    {"action": "through", "card_then": state["through_at"], "card_now": card_host._active.plan.card})
                assert len(state["measured"]["missed_presses"]) < 3, "Through the Day never turned on"
                state.pop("through_wait")
                state["through_at"] = card_host._active.plan.card
                press(*card_hit("through"))
                return .4
            checks["no_press_missed_the_card"] = not state["measured"].get("missed_presses")
            if not reveal(("until_open", None)):
                return .2
            press(*card_hit("until_open"))
            state["phase"] = "sky_until"
            return .4
        if phase == "sky_until":
            if not reveal(("until", "BLUE_HOUR")):
                return .2
            capture("sky-1b-until-open.png")
            press(*card_hit("until", "BLUE_HOUR"))
            state["phase"] = "sky_until_picked"
            return .4
        if phase == "sky_until_picked":
            checks["through_the_day_sets_the_run"] = card().request().get("animate", {}).get("to") == "BLUE_HOUR"
            if not reveal(("through", None)):
                return .2
            press(*card_hit("through"))   # Back to a still sky for the view comparison below.
            state["phase"] = "sky_press_apply"
            return .4
        if phase == "sky_press_apply":
            # Apply is the kit's footer: whole in view as the card stands, with no scroll (it was wheeled to before
            # the kit kept the action row; a view too short for the heading, footer and a row scrolls it too).
            if "apply_is_in_view_without_a_scroll" not in checks:
                checks["apply_is_in_view_without_a_scroll"] = whole_on_card(("apply", None)) or any(
                    section["whole"] for section in card_host._active.plan.scroll.values())
            if not reveal(("apply", None)):
                return .2
            if "the_preview_is_on_at_a_push" not in checks:   # A step recorded while the preview shows (SHOULD-3).
                from angelo_agent import sky_preview
                checks["the_preview_is_on_at_a_push"] = sky_preview.MARK in bpy.context.scene
                bpy.ops.ed.undo_push(message="QA: a step while the preview is on")
            press(*card_hit("apply"))
            state["phase"] = "sky_applied"
            return .8
        if phase == "sky_applied":
            if not wait(phase, lambda: card().phase in ("done", "failed")):
                return .2
            facts = sky_system.facts(bpy.context.scene)
            state["measured"]["sky_facts"] = facts
            checks["sky_apply_succeeds"] = card().phase == "done" and facts["applied"]
            checks["sky_has_clouds_and_haze"] = facts["clouds"] > 0 and facts["haze"] is not None
            checks["sky_kept_the_scene_world"] = sky_system.ref(bpy.context.scene, sky_system.PREVIOUS_REF) is not None
            press(*card_hit("close"))
            state["phase"] = "sky_look"
            return 3.0   # Material Preview's first frames of the new world.
        if phase == "sky_look":
            after = capture("sky-2-applied.png")
            before, now = view3d_pixels(Path(state["before_shot"])), view3d_pixels(after)
            changed = sum(a != b for a, b in zip(before, now)) / max(1, len(now))
            state["measured"]["sky_view_changed"] = round(changed, 4)
            checks["the_camera_view_shows_the_sky"] = changed > 0.2
            state["world_applied"] = bpy.context.scene.world.name
            state["phase"] = "sky_undo"
            return .5
        if phase in ("sky_undo", "sky_redo"):   # Ctrl+Z after Apply: the scene before the card, never the preview.
            area = largest_view()
            for value in ('PRESS', 'RELEASE'):
                event('Z', area.x + area.width // 2, area.y + area.height // 2, value=value, ctrl=True,
                      shift=phase == "sky_redo")
            state["phase"] = phase + "ne"
            return .6
        if phase == "sky_undone":
            from angelo_agent import sky_preview
            def back():
                world = bpy.context.scene.world
                return (world.name if world else None) == state["world_before"]
            if not wait(phase, lambda: back() and sky_preview.MARK not in bpy.context.scene, limit=5):
                return .2
            checks["undo_after_apply_gives_the_world_before_the_card"] = back()
            state["phase"] = "sky_redo"
            return .4
        if phase == "sky_redone":
            if not wait(phase, lambda: bpy.context.scene.world.name == state["world_applied"], limit=5):
                return .2
            checks["redo_gives_the_applied_sky_back"] = sky_system.facts(bpy.context.scene)["applied"]
            state["phase"] = "plus_sky_again"
            return .5
        if phase == "plus_sky_again":
            if not wait(phase, lambda: open_plus_row("sky"), limit=20):
                return .4
            state["phase"] = "sky_again"
            return .8
        if phase == "sky_again":
            if not wait(phase, lambda: card_host.is_active("sky") and card_host._active.plan is not None):
                return .2
            # Opened again this session: as the person left it, open (card_fold's choice stands; sky_card.SESSION).
            checks["reopened_it_stays_as_the_person_left_it"] = card().fold.folded is False
            if "an_applied_sky_offers_take_off" not in checks:   # In the footer beside Cancel and Apply, no scroll.
                checks["an_applied_sky_offers_take_off"] = whole_on_card(("take_off", None)) or any(
                    section["whole"] for section in card_host._active.plan.scroll.values())
            if not choose("haze", "FOG"):
                return .4
            state["phase"] = "sky_fog_live"
            return .4
        if phase == "sky_fog_live":
            if not wait(phase, lambda: (sky_system.state(bpy.context.scene).get("request") or {}).get("haze")
                        == "FOG", limit=10):
                return .2
            capture("sky-3-reopened-fog.png")
            press(*card_hit("close"))
            state["phase"] = "sky_cancelled"
            return .8
        if phase == "sky_cancelled":
            request = sky_system.state(bpy.context.scene).get("request") or {}
            checks["cancel_puts_the_applied_sky_back"] = not card_host.is_active("sky") and \
                request.get("haze") == "LIGHT" and request.get("clouds") == "SCATTERED"
            state["phase"] = "plus_place"
            return .5
        if phase == "plus_place":
            if not wait(phase, lambda: open_plus_row("light_place"), limit=20):
                return .4
            state["phase"] = "place_move"
            return .8
        if phase == "place_move":
            target = (2.0, -1.0, 0.0)
            state["place_xy"] = floor_pixel(target)
            event('MOUSEMOVE', *state["place_xy"], value='NOTHING')
            state["phase"] = "place_wheel"
            return .5
        if phase == "place_wheel":
            lights = [o for o in bpy.context.scene.objects if o.type == 'LIGHT']
            state["measured"]["placed_before_wheel"] = [o.name for o in lights]
            light = lights[0] if lights else None
            checks["place_light_follows_the_pointer"] = light is not None and \
                abs(light_system.rig_facts(bpy.context.scene)[0]["aim_error"]) < 0.05
            if light is not None:
                state["light"] = light.name
                state["before_wheel"] = (light.data.energy,
                                         (light.matrix_world.translation - Vector((2.0, -1.0, 0.0))).length)
            capture("light-0-placing.png")
            for value in ('PRESS',):
                event('WHEELUPMOUSE', *state["place_xy"], value=value)
            state["phase"] = "place_click"
            return .5
        if phase == "place_click":
            light = bpy.data.objects[state["light"]]
            distance = (light.matrix_world.translation - Vector((2.0, -1.0, 0.0))).length
            energy0, distance0 = state["before_wheel"]
            irradiance = lambda e, d: e / (d * d)   # noqa: E731  Inverse square: the light on the point.
            state["measured"]["wheel"] = {"before": [energy0, distance0], "after": [light.data.energy, distance]}
            checks["wheel_brings_it_nearer_keeping_the_light"] = distance < distance0 and \
                abs(irradiance(light.data.energy, distance) / irradiance(energy0, distance0) - 1) < 0.02
            event('LEFTMOUSE', *state["place_xy"])
            event('LEFTMOUSE', *state["place_xy"], value='RELEASE')
            state["phase"] = "place_kept"
            return .8
        if phase == "place_kept":
            # Blender lists every undoable operator; its redo panel needs REGISTER too (WM_operator_last_redo),
            # and shows as the 3D view's HUD region.
            last = bpy.context.window_manager.operators[-1].bl_idname if bpy.context.window_manager.operators else ""
            area = largest_view()
            hud = [(r.width, r.height) for r in area.regions if r.type == 'HUD']
            options = bpy.types.ANGELO_OT_light_place.bl_options
            state["measured"]["redo_panel"] = {"last_operator": last, "hud": hud, "options": sorted(options)}
            checks["placing_opens_no_redo_panel"] = "REGISTER" not in options and \
                not any(w > 1 and h > 1 for w, h in hud)
            light_system.new_light(bpy.context.scene, "POINT", "Second Light")   # Another light to solo against.
            state["phase"] = "plus_lights"
            return .8
        if phase == "plus_lights":
            if not wait(phase, lambda: open_plus_row("light_list"), limit=20):
                return .4
            state["phase"] = "lights_card"
            return .8
        if phase == "lights_card":
            if not wait(phase, lambda: card_host.is_active("light_list") and card_host._active.plan is not None):
                return .2
            names = [row["name"] for row in light_system.lights(bpy.context.scene) if row["type"] != "WORLD"]
            checks["lights_card_lists_the_placed_light"] = state["light"] in names and "Second Light" in names
            if not reveal(("pick", state["light"])):
                return .2
            press(*card_hit("pick", state["light"]))
            state["phase"] = "lights_solo"
            return .5
        if phase == "lights_solo":
            if not wait(phase, lambda: card().body is not None, limit=5):
                return .2
            keeps_clear("lights_card_keeps_clear_of_the_light", card().body)
            from angelo_agent import card_keep_clear as keep
            share = state["measured"]["lights_card_keeps_clear_of_the_light"]["hidden"]
            checks["open_over_the_light_the_lights_card_peeks"] = \
                (card_host._active.plan.peek is not None) is (share > keep.COVER_LIMIT)
            capture("light-1-card.png")
            state["open_height"] = card_host._active.plan.card[3]
            press(*card_hit("collapse"))   # CK-1 (card_fold): the chevron folds it to its title bar.
            state["phase"] = "lights_folded"
            return .4
        if phase == "lights_folded":
            if not wait(phase, lambda: card().fold.folded is True and not qa_hit_names("pick"), limit=5):
                return .2   # Folded, and laid out folded (no light rows in its plan).
            plan = card_host._active.plan
            checks["the_lights_card_folds_to_its_title_bar"] = plan.card[3] < state["open_height"] / 2
            drawn = " ".join(str(op[1]) for op in plan.ops if op[0] == "text").split()   # Wrapped, maybe mirrored.
            checks["folded_it_names_the_picked_light"] = all(word in drawn for word in state["light"].split())
            capture("light-1b-folded.png")
            press(*card_hit("move", "expand"))   # Its title row opens it again.
            state["phase"] = "lights_unfolded"
            return .4
        if phase == "lights_unfolded":
            if not wait(phase, lambda: card().fold.folded is False and bool(qa_hit_names("pick")), limit=5):
                return .2
            press(*card_hit("open", "gobo"))
            state["phase"] = "lights_gobo"
            return .4
        if phase == "lights_gobo":
            capture("light-1b-pattern-list.png")
            press(*card_hit("gobo", "WINDOW"))
            state["phase"] = "lights_gobo_set"
            return .6
        if phase == "lights_gobo_set":
            light = bpy.data.objects[state["light"]]
            checks["pattern_from_the_card"] = light.get("angelo_gobo") == "WINDOW" and any(
                c.get("angelo_gobo") for c in light.children)
            if not reveal(("state", "SOLO")):
                return .2
            press(*card_hit("state", "SOLO"))
            state["phase"] = "lights_soloed"
            return .6
        if phase == "lights_soloed":
            rows = {r["name"]: r for r in light_system.lights(bpy.context.scene) if r["type"] != "WORLD"}
            checks["solo_leaves_only_it_on"] = rows[state["light"]]["solo"] and not rows["Second Light"]["on"]
            capture("light-2-solo.png")
            press(*card_hit("close"))
            state["phase"] = "undo"
            return .6
        if phase == "undo":
            area = largest_view()
            for value in ('PRESS', 'RELEASE'):
                event('Z', area.x + area.width // 2, area.y + area.height // 2, value=value, ctrl=True)
            state["phase"] = "undone"
            return 1.0
        if phase == "undone":
            rows = {r["name"]: r for r in light_system.lights(bpy.context.scene) if r["type"] != "WORLD"}
            checks["one_undo_takes_the_solo_back"] = state["light"] in rows and not rows[state["light"]]["solo"]
            capture("light-3-undone.png")
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
