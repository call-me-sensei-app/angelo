# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals by hand in the running app: the + menu row, the Decals card, the hand tool, G, Undo and the bake.

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. Checked against doc/angelo/decals.rst, "The card" and "The hand tool": the chat bar's + menu (Model >
Decals) opens the card with a drawn thumbnail for every library item; Signs lists the sign decals; Place on a Surface
closes the card and starts the hand tool; a click on the crate in the 3D view places the chosen decal there, which
passes its placement checks (on the surface, shading like it, fully on it) and shows in the view; Esc ends the tool
(a later click places nothing); Ctrl+Z takes the decal away and Ctrl+Shift+Z brings it back; G moves it and it fits
itself to the surface where it lands; the card's Bake into Textures writes the decal into the crate's maps and hides
it, and Show Decals Again restores both.

Run through ``run_native_suites.py --gui --include test_blender_decals_card``; check ``decals-card.json`` for
``success`` and ``phase == "complete"``. The screenshots are the GUI proof (Director, the default view).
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
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)
from decals_card_support import (  # noqa: E402  (the suite's stateless helpers)
    at, build_scene, card, card_hit, chat, crate_point, decals, has_hit, key, move, pixels_around, press,
    view, view3d, window)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-decals-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "decals-card.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()


def capture(name, settle=2):
    """A window screenshot after ``settle`` redraws (Material Preview's dithered transparency accumulates over
    samples: a software-GL display needs dozens before a decal's clear surround is clear)."""
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=settle)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DECALS_CARD", json.dumps({"success": state["success"], "phase": state["phase"],
                                            "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def open_from_plus_menu(next_phase, shot):
    kind, rect = qa_plus_menu.step(view(), "popup_add_open", "decals")
    state["measured"].setdefault("plus_menu_steps", []).append(kind)
    if kind in ("open", "back", "scroll", "scroll_up", "wait"):
        wait("plus_row_" + next_phase, lambda: False, limit=8)
        if kind in ("scroll", "scroll_up"):
            wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
            for value in ('PRESS', 'RELEASE'):
                window().event_simulate(type=wheel, value=value, x=at(rect)[0], y=at(rect)[1])
        elif rect is not None:
            press(*at(rect))
        return False
    if shot:
        capture(shot)
    checks["the_plus_menu_row_opens_the_card_" + next_phase] = kind == "click"
    if kind == "click":
        press(*at(rect))
    state["phase"] = next_phase
    return True


def tick():
    from angelo_agent import card_host, decal_spec, decal_verify, director
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 360 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            crate = build_scene()
            state["crate"] = (len(crate.data.vertices), len(crate.data.uv_layers), len(crate.modifiers))
            state["before_shot"] = str(capture("decals-0-scene.png"))
            rect = next((r for r, a, v in view().get("hits", []) if a == "attach"), None)
            if rect is not None:
                press(*at(rect))
            state["phase"] = "plus"
            return .6
        if phase in ("plus", "plus_again"):
            if wait(phase, lambda: qa_plus_menu.is_open(view()), limit=8):
                done = open_from_plus_menu("card" if phase == "plus" else "bake_card",
                                           "decals-1-plus-menu.png" if phase == "plus" else None)
                return .8 if done else .4
            return .3
        if phase == "card":
            if not wait(phase, lambda: card_host.is_active("decals") and card_host._active.plan is not None):
                return .2
            checks["every_item_has_a_drawn_thumbnail"] = len(card().painters) == len(decal_spec.LIBRARY)
            # CK-1 (card_fold): the card opens in the corner that hides least of the crate; where open it would hide
            # more than a quarter of it everywhere (the 1024 x 700 window) it opens folded to its title. Either way
            # the crate stays in view (COVER_LIMIT).
            from angelo_agent import card_keep_clear
            area, region = view3d()
            crate_rect = card_keep_clear.screen_rect(region, area.spaces.active.region_3d, [bpy.data.objects["Crate"]])
            plan = card_host._active.plan
            hidden = card_keep_clear.covered(plan.card, crate_rect)
            state["measured"]["card_hides_share_of_crate"] = round(hidden, 3)
            state["measured"]["card_opened_folded"] = bool(card().fold.folded)
            state["measured"]["card_width_px"] = round(plan.card[2])
            # card_fold's contract: clear of it (COVER_LIMIT), or open over less than FOLD_SHARE of it and see-through
            # while the pointer is away (Plan.peek), or folded and clear of it.
            from angelo_agent import card_fold
            state["measured"]["card_peeks"] = plan.peek is not None
            checks["the_card_keeps_the_crate_in_view"] = crate_rect is not None and (
                hidden <= card_keep_clear.COVER_LIMIT
                or (not card().fold.folded and plan.peek is not None and hidden <= card_fold.FOLD_SHARE))
            capture("decals-2-card-relief.png")
            if card().fold.folded:
                state["crate_rect"] = crate_rect
                press(*card_hit("title", "expand"))   # The folded title row opens it.
                state["phase"] = "unfolded"
                return .5
            press(*card_hit("group", "IMAGE"))
            state["phase"] = "signs"
            return .5
        if phase == "unfolded":
            from angelo_agent import card_keep_clear
            if not wait(phase, lambda: not card().fold.folded and has_hit("group", "IMAGE"), limit=10):
                return .2
            plan = card_host._active.plan
            hidden = card_keep_clear.covered(plan.card, state["crate_rect"])
            state["measured"]["open_card_hides_share_of_crate"] = round(hidden, 3)
            checks["the_folded_title_row_opens_the_card"] = not card().fold.folded
            # Open over the crate, it is see-through while the pointer is away (Plan.peek, card_draw.peeking).
            checks["open_over_the_crate_it_peeks"] = hidden <= card_keep_clear.COVER_LIMIT or plan.peek is not None
            capture("decals-2b-card-opened.png")
            press(*card_hit("group", "IMAGE"))
            state["phase"] = "signs"
            return .5
        if phase == "signs":
            if not wait(phase, lambda: has_hit("pick", "warning_sign"), limit=10):   # The card draws the page.
                return .2
            checks["signs_lists_the_sign_decals"] = card().group == "IMAGE" and \
                [item.kind for item in card().items()] == ["IMAGE"] * len(card().items())
            press(*card_hit("pick", "warning_sign"))
            state["phase"] = "picked"
            return .4
        if phase == "picked":
            checks["the_pick_is_chosen"] = card().item == "warning_sign"
            key('RIGHT_ARROW')
            state["phase"] = "arrowed"
            return .4
        if phase == "arrowed":
            from angelo_agent import ui_text
            expected = "hazard_stripes" if ui_text.is_rtl() else "voltage_sign"   # The grid is mirrored there.
            checks["an_arrow_key_moves_the_choice"] = card().item == expected
            key('LEFT_ARROW')
            state["phase"] = "arrowed_back"
            return .4
        if phase == "arrowed_back":
            checks["the_other_arrow_moves_it_back"] = card().item == "warning_sign"
            key('DOWN_ARROW')   # One row of the grid as laid out (its columns).
            state["phase"] = "arrowed_down"
            return .4
        if phase == "arrowed_down":
            ids = [item.id for item in card().items()]
            from angelo_agent import decal_card
            row = decal_card.COLUMNS   # The grid's columns: the arrow keys' row.
            state["measured"]["card_columns"] = row
            checks["down_moves_one_row_of_the_grid_shown"] = card().item == ids[min(ids.index("warning_sign") + row,
                                                                                    len(ids) - 1)]
            key('UP_ARROW')
            state["phase"] = "arrowed_up"
            return .4
        if phase == "arrowed_up":
            checks["up_moves_it_back"] = card().item == "warning_sign"
            capture("decals-3-card-signs.png")
            press(*card_hit("place"))
            state["phase"] = "tool"
            return 1.0
        if phase == "tool":
            from angelo_agent import decal_tool
            if not wait(phase, lambda: decal_tool.placing[0] == 1, limit=6):
                return .2
            checks["place_closes_the_card_and_starts_the_tool"] = not card_host.is_active("decals")
            checks["the_view_shows_materials_while_placing"] = \
                view3d()[0].spaces.active.shading.type in {'MATERIAL', 'RENDERED'}
            # The first Material Preview compiles EEVEE's shaders; until then the view is cleared and the crate is
            # gone (UI/UX audit DC-3). The proof shots show the ready view, as the person sees it a moment later.
            if not wait("tool_compiled", lambda: not bpy.app.is_job_running('SHADER_COMPILATION'), limit=180):
                return .5
            state["measured"].setdefault("tool_preview_compile_s", round(
                time.monotonic() - state["since"]["tool_compiled"], 1))
            x, y = crate_point()
            state["click"] = (x, y)
            state["before_shot"] = str(capture("decals-3b-tool-started.png", settle=64))   # Same shading as the result.
            move(x, y)
            state["phase"] = "hovering"
            return .6
        if phase == "hovering":   # The tool has seen the pointer: its translucent preview sits under it.
            x, y = state["click"]
            hovered = capture("decals-3c-preview.png", settle=8)
            before = pixels_around(Path(state["before_shot"]), x, y)
            now = pixels_around(hovered, x, y)
            changed = sum(a != b for a, b in zip(before, now)) / max(1, len(now))
            state["measured"]["pixels_changed_by_preview"] = round(changed, 4)
            checks["the_tool_previews_the_decal_under_the_pointer"] = changed > 0.05
            press(x, y)
            state["phase"] = "placed"
            return 1.0
        if phase == "placed":
            if not wait(phase, lambda: len(decals()) == 1, limit=10):
                return .3
            made = decals()[0]
            stored = json.loads(made.angelo_decal.facts)
            state["measured"]["placed"] = stored["facts"]
            checks["a_click_places_the_chosen_decal_on_the_crate"] = made.angelo_decal.host.name == "Crate" and \
                made.angelo_decal.item == "warning_sign"
            checks["the_placed_decal_passes_its_checks"] = all(c["passed"] for c in stored["checks"])
            after = capture("decals-4-placed.png", settle=64)
            before = pixels_around(Path(state["before_shot"]), *state["click"])
            now = pixels_around(after, *state["click"])
            changed = sum(a != b for a, b in zip(before, now)) / max(1, len(now))
            state["measured"]["pixels_changed_at_click"] = round(changed, 4)
            checks["the_view_shows_the_decal"] = changed > 0.05
            # A click on another editor while the tool runs is that editor's (break-it S4): the chat's + button. The
            # chat leaves its canvas to a running hand tool and says so (canvas_blocking: "never a silent click").
            plus = next((r for r, a, v in view().get("hits", []) if a == "attach"), None)   # The composer's +.
            if plus is None:
                raise AssertionError("No + button in the chat to click while placing")
            view().pop("blocked", None)
            press(*at(plus))
            state["phase"] = "outside_click"
            return .5
        if phase == "outside_click":
            from angelo_agent import decal_tool
            if not wait(phase, lambda: view().get("blocked") is not None, limit=6):
                return .2
            holders = list(view()["blocked"][0])
            state["measured"]["chat_says_held_by"] = holders
            checks["a_click_outside_the_view_reaches_that_editor"] = bool(holders)   # The chat got it, said by whom.
            checks["a_click_outside_the_view_places_nothing"] = len(decals()) == 1
            checks["the_tool_keeps_running_after_a_click_elsewhere"] = decal_tool.placing[0] == 1
            capture("decals-4b-chat-says-tool-holds-it.png", settle=4)
            key('ESC')
            state["phase"] = "undo"
            return .8
        if phase == "undo":
            from angelo_agent import decal_tool
            state["measured"]["tools_running_after_esc"] = decal_tool.placing[0]
            checks["esc_ends_the_tool_at_once"] = decal_tool.placing[0] == 0
            key('Z', ctrl=True)
            state["phase"] = "undone"
            return 1.0
        if phase == "undone":
            if not wait(phase, lambda: len(decals()) == 0, limit=4):
                return .3
            # What wait() waited for, recorded as itself: no decal left, and the crate it sat on still there.
            checks["one_undo_takes_the_decal_away"] = len(decals()) == 0 and "Crate" in bpy.data.objects
            key('Z', ctrl=True, shift=True)
            state["phase"] = "redone"
            return 1.0
        if phase == "redone":
            if not wait(phase, lambda: len(decals()) == 1, limit=6):
                return .3
            checks["redo_brings_it_back"] = len(decals()) == 1
            press(*state["click"])   # Esc ended the tool: this click selects, it places nothing.
            state["phase"] = "ended"
            return 1.0
        if phase == "ended":
            checks["esc_ends_the_tool"] = len(decals()) == 1
            made = decals()[0]
            bpy.ops.object.select_all(action='DESELECT')
            made.select_set(True)
            bpy.context.view_layer.objects.active = made
            state["moved_from"] = tuple(made.matrix_world.translation)
            x, y = state["click"]
            move(x, y)
            key('G')
            state["phase"] = "grab"
            return .4
        if phase == "grab":
            x, y = state["click"]
            area, region = view3d()
            move(x + region.width * 0.03, y + region.height * 0.03)
            state["phase"] = "drop"
            return .4
        if phase == "drop":
            x, y = state["click"]
            area, region = view3d()
            press(x + region.width * 0.03, y + region.height * 0.03)
            state["phase"] = "moved"
            return 1.0
        if phase == "moved":
            made = decals()[0]
            facts = decal_verify.decal_facts(made)
            state["measured"]["moved"] = facts
            moved = (made.matrix_world.translation - __import__("mathutils").Vector(state["moved_from"])).length
            checks["g_moves_the_decal"] = moved > 1e-4
            checks["the_moved_decal_fits_the_surface_where_it_lands"] = facts["faces"] > 0 and \
                0.25 <= facts["lift_min"] and facts["lift_max"] <= 2.5 and facts["normal_error_deg"] <= 2.0
            capture("decals-5-moved.png", settle=64)
            state["moved_to"] = tuple(made.matrix_world.translation)
            key('Z', ctrl=True)
            state["phase"] = "move_undone"
            return 1.0
        if phase in ("move_undone", "move_redone"):
            import mathutils
            bpy.context.view_layer.update()   # Undo restores the data; world matrices follow at the next evaluation.
            made = decals()[0]
            want = state["moved_from"] if phase == "move_undone" else state["moved_to"]
            where = (made.matrix_world.translation - mathutils.Vector(want)).length < 1e-4
            facts = decal_verify.decal_facts(made)
            fits = facts["faces"] > 0 and 0.25 <= facts["lift_min"] and facts["lift_max"] <= 2.5 and \
                facts["normal_error_deg"] <= 2.0
            state["measured"][phase] = {"where": where, "now": list(made.matrix_world.translation), "want": list(want),
                                        "parent": made.parent.name if made.parent else None, **{k: facts[k] for k in ("faces", "lift_min", "lift_max")}}
            if phase == "move_undone":
                checks["undo_puts_the_move_back_and_it_still_fits"] = where and fits
                key('Z', ctrl=True, shift=True)
                state["phase"] = "move_redone"
                return 1.0
            checks["redo_moves_it_again_and_it_still_fits"] = where and fits
            state["phase"] = "panel"
            return .3
        if phase == "panel":
            made = decals()[0]
            # The Decal panel's item switch and opacity, as Properties runs them.
            checks["the_decal_panel_shows_for_a_decal"] = bpy.types.ANGELO_PT_decal.poll(
                type("Context", (), {"object": made})())
            with bpy.context.temp_override(window=window(), object=made, active_object=made):
                bpy.ops.angelo.decal_set_item(item="no_entry")
            made.angelo_decal.opacity = 0.5
            checks["switching_the_item_redraws_it_in_place"] = made.angelo_decal.item == "no_entry" and \
                any(m.get("angelo_decal_key", "").find("no_entry") >= 0 for m in made.data.materials) and \
                len(made.data.polygons) > 0
            capture("decals-5b-switched.png", settle=64)
            bpy.ops.object.select_all(action='DESELECT')
            crate = bpy.data.objects["Crate"]
            crate.select_set(True)
            bpy.context.view_layer.objects.active = crate
            rect = next((r for r, a, v in view().get("hits", []) if a == "attach"), None)
            if rect is not None:
                press(*at(rect))
            state["phase"] = "plus_again"
            return .6
        if phase == "bake_card":
            if not wait(phase, lambda: card_host.is_active("decals") and card_host._active.plan is not None):
                return .2
            checks["the_card_offers_the_bake_for_the_crate"] = card().host == "Crate" and card().count == 1
            checks["the_card_opens_as_the_person_left_it"] = not card().fold.folded   # Opened in the first card.
            if card().fold.folded:
                press(*card_hit("title", "expand"))
                return .5
            press(*card_hit("size", "1024"))
            state["phase"] = "baking"
            return .4
        if phase == "baking":
            if not wait(phase, lambda: card().size == 1024 and has_hit("bake"), limit=10):
                return .2
            press(*card_hit("bake"))
            state["phase"] = "baked"
            return 1.0
        if phase == "baked":
            if not wait(phase, lambda: card().baked or card().error, limit=60):
                return .3
            crate = bpy.data.objects["Crate"]
            made = decals()[0]
            checks["bake_writes_the_crate_maps_and_hides_the_decal"] = not card().error and \
                crate.material_slots[0].material.name.startswith("Angelo Decals Baked") and made.hide_render
            state["measured"]["bake_error"] = card().error
            if not wait("baked_drawn", lambda: has_hit("unbake"), limit=10):
                return .2
            capture("decals-6-baked.png", settle=64)
            press(*card_hit("unbake"))
            state["phase"] = "unbaked"
            return .8
        if phase == "unbaked":
            crate = bpy.data.objects["Crate"]
            checks["show_decals_again_restores"] = crate.material_slots[0].material.name == "Crate paint" and \
                not decals()[0].hide_render
            checks["the_crate_itself_is_unchanged"] = (len(crate.data.vertices), len(crate.data.uv_layers),
                                                       len(crate.modifiers)) == tuple(state["crate"])
            press(*card_hit("close"))
            capture("decals-7-done.png")
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
