# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every state of the Bake Maps card, captured and checked (doc/angelo/long_jobs.rst, "Texture sets"; the card in
``bake_maps_card.py``).

Real default startup (Director Mode with the chat) and real keys (``Window.event_simulate``); no provider, account or
network. States: nothing selected (the notice and Close only); two name-paired pieces in English at 1x and 2x
interface scale (the card fits inside the view at both; at 2x it scales down rather than spilling); in Arabic (the new
controls translated, the card laid out right to left by the kit); by keyboard (Tab reaches One Texture Set for All
and Space turns it on, with the focus ring drawn); a low piece without UVs (named on the card with its fix before
anything starts, Bake disabled; Unwrap lays its UVs out and Bake comes back); and the custom packed map, opened and
named by real typing (a space becomes "_", a slash is not typed). The variants run the same states in German
(``ANGELO_BAKE_CARD_QA_LANGUAGE``) and in a 1024 x 700 window. The screenshots are the GUI proof;
bake-card-states.json lists them with every check.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json, tempfile, time, traceback  # noqa: E401
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402
import qa_hit  # noqa: E402
import qa_look  # noqa: E402
import qa_waits  # noqa: E402
import bake_card_qa  # noqa: E402  (the card clear of what it bakes)
from bake_card_qa import offered, scrolled, texts, unseen  # noqa: E402  (read from the card and its plan)

bake_card_qa.watch_draws()   # Every card draw from here on: what in_view judges.
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bake-card-states-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "bake-card-states.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def whole_folder(plan, folder="Texture sets/Crate_low maps"):
    """The subtitle's folder on one line, never broken at its own spaces (no-break spaces, an isolated unit)."""
    return any(folder in text.replace("\u00a0", " ") for text in texts(plan))


def actions(plan):
    return [action for _rect, action, _value in plan.hits]


def active():
    from angelo_agent import card_host
    return card_host._active


def region_of(entry):
    area = next(a for a in window().screen.areas if a.session_uid == entry.area)
    return next(r for r in area.regions if r.type == 'WINDOW')


def fits(entry):
    """The card's rectangle (``card_kit.Plan.card``: x, y, width, height) lies inside its view region."""
    x, y, width, height = entry.plan.card
    region = region_of(entry)
    state["measured"].setdefault("card_rects", []).append([x, y, width, height, region.width, region.height])
    return x >= 0 and y >= 0 and x + width <= region.width + 0.5 and y + height <= region.height + 0.5


def in_view(entry):
    """``(action, value)`` of each control the card's last draw drew WHOLLY in view (``bake_card_qa.whole_controls``:
    its full bounds inside the view and the clip it was drawn under; the reviews of f4a849770ff and bcf643173f3)."""
    region = region_of(entry)
    return bake_card_qa.whole_controls(entry.plan, region.width, region.height)


def drawn_now(plan, limit=5.0):
    """Whether ``plan`` has been drawn (``bake_card_qa.drawn``); asks for its draw and fails after ``limit``
    seconds of waiting for it."""
    if bake_card_qa.drawn(plan) is not None:
        state.pop("draw_wait", None)
        return True
    region_of(active()).tag_redraw()
    began = state.setdefault("draw_wait", time.monotonic())
    assert time.monotonic() - began < limit, "The card's plan was never drawn"
    return False


def controls_out_of_view(entry):
    """The offered controls (``offered``) the plan lacks or does not draw wholly in view. Empty: it shows them all."""
    return unseen(offered(entry.card), in_view(entry))


def open_card():
    from angelo_agent import card_host
    if card_host.is_active("bake_maps"):
        card_host.active_card().act("close", None, card_host.Host(card_host._active))
    with bpy.context.temp_override(window=window()):
        bpy.ops.angelo.bake_maps()


def drawn():
    from angelo_agent import card_host
    return card_host.is_active("bake_maps") and card_host._active.plan is not None


def turn(wheel, times=12):
    """The wheel turned over what scrolls (the card's options; else the card), at its centre, as a person scrolls a
    card that does not fit."""
    plan, region = active().plan, region_of(active())
    boxes = [box["rect"] for box in plan.scroll.values()]
    x0, y0, w, h = boxes[0] if boxes else plan.card
    x, y = qa_hit.ipoint(qa_hit.CARD, region, (x0, y0, w, h))   # Where the card draws its centre, any scale or direction.
    for _turn in range(times):
        for value in ('PRESS', 'RELEASE'):
            window().event_simulate(type=wheel, value=value, x=x, y=y)


def press(key, shift=False):
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=key, value=value, shift=shift, x=window().width // 3, y=window().height // 2)


def type_key(key, text="", shift=False):
    """A key typed into the field being edited: its press carries ``text``, as the keyboard gives it."""
    at = dict(x=window().width // 3, y=window().height // 2, shift=shift)
    window().event_simulate(type=key, value='PRESS', unicode=text, **at) if text else \
        window().event_simulate(type=key, value='PRESS', **at)
    window().event_simulate(type=key, value='RELEASE', **at)


def select(names, active_name):
    bpy.ops.object.select_all(action='DESELECT')
    for name in names:
        bpy.data.objects[name].select_set(True)
    bpy.context.view_layer.objects.active = bpy.data.objects[active_name] if active_name else None


# The look the suite started in (its variant's language and scale), put back at the end: never a fixed one
# (LANE-RULES, GUI suites and the interface language).
START = qa_look.current()
LANGUAGE = os.environ.get("ANGELO_BAKE_CARD_QA_LANGUAGE") or START["values"]["language"]   # The variant's language for every state.
# The variant with the 3D view's tool header shown: a header drawn over the view's top lowers the card's room
# (card_room.place's top inset; 2.2.0 delta review S-B1). Each view's own setting is put back at the end.
TOOL_HEADER = os.environ.get("ANGELO_BAKE_CARD_QA_TOOL_HEADER") == "1"
_HEADERS = []


def show_tool_header():
    for area in window().screen.areas:
        if area.type == 'VIEW_3D':
            space = area.spaces.active
            _HEADERS.append((space, space.show_region_tool_header))
            space.show_region_tool_header = True


def set_locale(language, factor):
    """The interface in ``language`` at ``factor`` times the starting scale."""
    qa_look.restore(START)
    qa_look.apply(language=language, scale=START["values"]["ui_scale"] * factor)


def restore_look():
    qa_look.restore(START)
    for space, shown in _HEADERS:
        space.show_region_tool_header = shown


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error))
    restore_look()
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BAKE_CARD_STATES", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def tick():
    from angelo_agent import card_host, director
    from angelo_agent.ui_text import iface_
    from angelo_agent import bake_maps_card as card_module
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 300 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            import bake_maps_fixtures as fx
            fx.pieces()
            set_locale(LANGUAGE, 1.0)
            if TOOL_HEADER:
                show_tool_header()
            select([], None)
            open_card()
            state["phase"] = "empty"
            return .5
        if phase == "empty":
            if not wait(phase, drawn):
                return .2
            plan = active().plan
            state["measured"]["empty_texts"] = texts(plan)
            state["measured"]["empty_expected"] = iface_(card_module.NO_SELECTION)
            # A paragraph wraps into lines: the notice is read whole, as its lines join.
            checks["nothing_selected_says_what_to_select"] = " ".join(iface_(card_module.NO_SELECTION).split()) in \
                " ".join(" ".join(texts(plan)).split())
            checks["nothing_selected_offers_only_close"] = set(actions(plan)) == {"close"}
            capture("bake-card-0-empty.png")
            select(["Crate_low", "Crate_high", "Ball_low", "Ball_high"], "Crate_low")
            open_card()
            state["phase"] = "english"
            return .5
        if phase == "english":
            if not wait(phase, drawn):
                return .2
            card = card_host.active_card()
            card.high_to_low, card.atlas, card.mesh = True, True, {"CURVATURE", "MATERIAL_ID"}
            card._version += 1
            card_host.refresh("bake_maps")
            state["phase"] = "english_shot"
            return .5
        if phase == "english_shot":
            checks["english_fits_its_view"] = fits(active())
            checks["english_says_the_pairs"] = any(text.startswith(iface_("Pairs by name: {pairs}. Angelo measures "
                                                                           "how far each pair's rays reach.",
                                                                           pairs="")[:10])
                                                   for text in texts(active().plan))
            checks["the_folder_name_stays_whole"] = whole_folder(active().plan)
            checks["it_hides_no_more_of_the_pieces_than_centred"] = bake_card_qa.keeps_clear(state["measured"],
                                                                                              "english_clear")
            capture("bake-card-1-two-pieces.png")   # Drawn in the variant's language: no language in its name.
            set_locale(LANGUAGE, 2.0)
            open_card()
            state["phase"] = "large"
            return .8
        if phase == "large":
            if not wait(phase, drawn):
                return .2
            checks["at_twice_the_scale_it_still_fits"] = fits(active())
            capture("bake-card-2-large.png")
            set_locale('ar_EG', 1.0)
            open_card()
            state["phase"] = "arabic"
            return .8
        if phase == "arabic":
            if not wait(phase, drawn):
                return .2
            card = card_host.active_card()
            card.high_to_low = True
            card.pack.expanded = True   # The custom packed map open too: its columns mirrored with the card.
            card._version += 1
            card_host.refresh("bake_maps")
            state["phase"] = "arabic_shot"
            return .5
        if phase == "arabic_shot":
            shown = texts(active().plan)
            from angelo_agent import bake_maps_card_pack as pack_module
            arabic = [iface_(card_module.ATLAS), iface_(card_module.MESH_MAPS), iface_(pack_module.TITLE),
                      iface_(pack_module.COMPONENTS[0]), iface_(pack_module.NAME)]
            state["measured"]["arabic_texts"] = shown
            state["measured"]["arabic_expected"] = arabic
            english = {card_module.ATLAS, card_module.MESH_MAPS, card_module.ATLAS_WHY, pack_module.TITLE,
                       pack_module.NAME, *pack_module.COMPONENTS}
            checks["arabic_translates_the_new_controls"] = all(text not in english for text in arabic) and \
                all(text in shown for text in arabic) and not english & set(shown)
            checks["arabic_fits_its_view"] = fits(active())
            checks["arabic_keeps_the_folder_name_whole"] = whole_folder(active().plan)
            checks["arabic_hides_no_more_of_the_pieces_than_centred"] = bake_card_qa.keeps_clear(state["measured"],
                                                                                                 "arabic_clear")
            capture("bake-card-3-arabic.png")
            card_host.active_card().pack.expanded = False
            set_locale(LANGUAGE, 1.0)
            open_card()
            state["phase"] = "keyboard"
            return .8
        if phase == "keyboard":
            if not wait(phase, drawn):
                return .2
            entry = active()
            order = entry.plan.focus_order
            checks["keyboard_reaches_the_new_controls"] = ("atlas", None) in order and ("mesh", "CURVATURE") in order
            ui = entry.ui
            if ui.focus != ("atlas", None):
                state["tabs"] = state.get("tabs", 0) + 1
                if state["tabs"] > len(order) + 2:
                    raise AssertionError("Tab never reached One Texture Set for All")
                press('TAB')
                return .25
            press('SPACE')
            state["phase"] = "keyboard_shot"
            return .5
        if phase == "keyboard_shot":
            card = card_host.active_card()
            checks["space_turns_on_one_texture_set"] = card.atlas is True
            capture("bake-card-4-keyboard.png")
            bpy.data.objects["Ball_low"].data.uv_layers.remove(bpy.data.objects["Ball_low"].data.uv_layers[0])
            card_host.refresh("bake_maps")
            state["phase"] = "refused"
            return .5
        if phase == "refused":
            card, plan = card_host.active_card(), active().plan
            title = iface_(card_module.NO_UV, name="Ball_low")
            # Named before anything starts, with its fix; Bake waits for it.
            checks["a_piece_without_uvs_is_named_with_its_fix"] = title in texts(plan) and \
                ("unwrap", "Ball_low") in [(action, value) for _rect, action, value in plan.hits]
            checks["bake_waits_for_the_uvs"] = "bake" not in actions(plan) and card.job is None
            state["measured"]["no_uv_texts"] = texts(plan)
            capture("bake-card-5-no-uvs.png")
            card.act("unwrap", "Ball_low", card_host.Host(card_host._active))   # Its click: the card suites.
            state["phase"] = "unwrapped"
            return .5
        if phase == "unwrapped":
            card = card_host.active_card()
            if not wait(phase, lambda: bool(bpy.data.objects["Ball_low"].data.uv_layers) and
                        "bake" in actions(active().plan), limit=60):
                return .3
            checks["unwrap_gives_the_piece_uvs_and_bake_comes_back"] = not card.missing_uvs() and card.job is None
            capture("bake-card-5-unwrapped.png")
            card.act("pack_toggle", None, card_host.Host(card_host._active))   # Its click: the card suites.
            state["phase"] = "pack"
            return .5
        if phase == "pack":
            card = card_host.active_card()
            plan = active().plan
            selects = [value for _rect, action, value in plan.hits if action == "pack_open"]
            ends = scrolled(plan)
            if selects != ["0", "1", "2", "3"] and state.get("pack_turns", 0) < 40 and \
                    any(most - offset >= 1.0 for offset, most in ends.values()):
                # Opened, the custom map can lie below the fold (a card never shrinks to fit: its options scroll,
                # FR-12): turned down a little at a time, as a person reaches it, until all of it shows or the
                # options end. Hits are cut to what shows.
                turn('WHEELDOWNMOUSE', 2)
                state["pack_turns"] = state.get("pack_turns", 0) + 1
                return .3
            state["measured"]["pack_scroll"] = {"turns": state.get("pack_turns", 0), "scroll": ends}
            checks["custom_packed_map_offers_name_and_four_components"] = selects == ["0", "1", "2", "3"] and \
                any(action == "pack_name" for _rect, action, _value in plan.hits)
            checks["custom_packed_map_makes_its_file"] = card.request().get("pack_files") == [
                "Packed:METALLIC,AO,0,1-ROUGHNESS"]
            checks["custom_packed_map_fits_its_view"] = fits(active())
            capture("bake-card-6-custom-pack.png")
            card.act("pack_name", None, card_host.Host(card_host._active))   # Its click: editing the name.
            for _letter in "Packed":
                type_key('BACK_SPACE')
            for kind, text in [('M', "M"), ('Y', "y"), ('SPACE', " "), ('M', "M"), ('A', "a"), ('S', "s"),
                               ('K', "k"), ('SLASH', "/"), ('TWO', "2")]:
                type_key(kind, text, shift=text.isupper())
            state["phase"] = "pack_typed"
            return .5
        if phase == "pack_typed":
            card = card_host.active_card()
            # Typed by real keys: a space becomes "_", a character no file name holds is not typed.
            state["measured"]["typed_name"] = card.pack.name.text
            checks["typed_pack_name_is_a_name_the_request_takes"] = card.request().get("pack_files") == [
                "My_Mask2:METALLIC,AO,0,1-ROUGHNESS"]
            capture("bake-card-7-custom-pack-named.png")
            card.auto, card.maps = False, set(card_module.MATERIAL_CHANNELS)   # The tallest state: the map list,
            card.high_to_low, card.atlas = True, True                       # every mesh map and the custom map.
            card.mesh = set(card_module.MESH_CHANNELS)
            card.pack.expanded = True
            card._version += 1
            card_host.refresh("bake_maps")
            state["phase"], state["map_list"] = "map_list", [(LANGUAGE, 1.0, "variant"), ("ar_EG", 1.0, "arabic")]
            return .5
        if phase == "map_list":
            # The map list in the variant's language and in Arabic, its top and turned to its end: the text never
            # below the interface scale (the kit's floor, FR-12); a card taller than its view scrolls (2.2.0 UI/UX
            # audit, the Bake every map card's tallest state).
            language, _factor, label = state["map_list"][0]
            plan = active().plan
            if state.get("top_turns", 0) < 80 and any(offset >= 0.5 for offset, _most in scrolled(plan).values()):
                turn('WHEELUPMOUSE', 3)   # Back to the options' top (an earlier state left them scrolled).
                state["top_turns"] = state.get("top_turns", 0) + 1
                return .2
            if not drawn_now(plan):
                return .05
            state["top_turns"] = 0
            checks["map_list_%s_starts_at_its_top" % label] = all(offset < 0.5 for offset, _most in
                                                                  scrolled(plan).values())
            interface = bpy.context.preferences.system.ui_scale   # The interface scale the card host lays out at.
            state["measured"]["map_list_" + label] = {"language": language, "scale": plan.scale,
                                                      "interface_scale": interface,
                                                      "scroll": scrolled(plan), "card": list(plan.card)}
            checks["map_list_%s_fits_its_view" % label] = fits(active())
            checks["map_list_%s_text_never_below_the_interface_scale" % label] = \
                plan.scale >= interface - 1e-6
            checks["map_list_%s_lists_every_map" % label] = all(
                iface_(card_module.CHANNEL_LABELS[key]) in texts(plan) for key in card_module.MATERIAL_CHANNELS[:3])
            # Its options stay reachable and Bake stays in view. At 1x (every variant: 1024 x 700 and larger) the room
            # holds the heading, the buttons and the whole card or an options window that scrolls; only a view too
            # small for those scrolls the whole card below its heading (card_kit_fit.unsection), Bake at its end
            # (test_native_bake_card_scroll; the b6edc4dae33 Mac 1 default window drew the whole card, no scroll).
            state["measured"]["map_list_%s_options_section" % label] = card_module.OPTIONS in plan.scroll
            if bpy.context.preferences.view.ui_scale <= 1.0 + 1e-6:   # The person's Resolution Scale (any display).
                # A whole card holds every control the card offers, each wholly in view (the review of a8e4be4adc2,
                # MUST 4: three maps and Bake alone must not pass); a scrolling one keeps its options section.
                whole = not plan.scroll and fits(active())
                missing = controls_out_of_view(active()) if whole else None
                state["seen"] = set(in_view(active()))
                region = region_of(active())
                state["measured"]["map_list_%s_top_explain" % label] = bake_card_qa.explain(
                    active().plan, region.width, region.height, unseen(offered(active().card), state["seen"]))
                state["bake_shown"] = [any(a == "bake" for a, _v in state["seen"])]
                state["measured"]["map_list_%s_controls_out_of_view" % label] = missing
                checks["map_list_%s_keeps_its_options_section_and_bake_in_view" % label] = \
                    (card_module.OPTIONS in plan.scroll or (whole and not missing)) and "bake" in actions(plan)
            capture("bake-card-8-map-list-%s-top.png" % label)
            state["phase"], state["list_turns"] = "map_list_end", 0
            return .1
        if phase == "map_list_end":
            label = state["map_list"][0][2]
            plan = active().plan
            ends = scrolled(plan)
            if "seen" in state and not drawn_now(plan):
                return .05   # Judged on the draw that follows the wheel, never on an older plan's.
            if "seen" in state:   # Every step of the scroll: what came into view, and whether Bake stayed whole in it.
                now = in_view(active())
                state["seen"] |= now
                state["bake_shown"].append(any(a == "bake" for a, _v in now))
            if state["list_turns"] < 80 and any(most - offset >= 1.0 for offset, most in ends.values()):
                turn('WHEELDOWNMOUSE', 3)   # Turned down to the options' end, as a person reads the rest.
                state["list_turns"] += 1
                return .2
            state["measured"]["map_list_%s_end" % label] = ends
            checks["map_list_%s_turns_to_its_end" % label] = all(abs(offset - most) < 1.0
                                                                 for offset, most in ends.values())
            checks["map_list_%s_reaches_bake_at_its_end" % label] = "bake" in actions(plan)
            if "seen" in state:   # Scrolled top to end, every offered control came into view and Bake never left it.
                passed_by = unseen(offered(active().card), state.pop("seen"))
                bake_shown = state.pop("bake_shown")
                state["measured"]["map_list_%s_controls_never_in_view" % label] = passed_by
                checks["map_list_%s_every_control_comes_into_view_and_bake_stays" % label] = \
                    not passed_by and all(bake_shown)
            capture("bake-card-9-map-list-%s-end.png" % label)
            turn('WHEELUPMOUSE', 3 * state["list_turns"] + 3)
            state["map_list"].pop(0)
            if state["map_list"]:
                set_locale(*state["map_list"][0][:2])
                card_host.refresh("bake_maps")
                state["phase"] = "map_list"
                return .8
            state["phase"], state["relayout"] = "relayout", {"factor": 1.0, "up": True, "path": [], "whole_seen": any(
                not state["measured"]["map_list_" + label]["scroll"] for label in ("variant", "arabic"))}
            return .2
        if phase == "relayout":   # Scrolled, then whole, in any window (bake_card_qa.relayout; 2.2.0 F5b @de: the
            plan, step = active().plan, state["relayout"]   # field's clip took a stale section scissor, cut Bake).
            if not drawn_now(plan):
                return .05
            region = region_of(active())   # Its unlimited height against the height the view let it take:
            went = bake_card_qa.relayout(step, plan, not plan.scroll and fits(active()),
                                         plan.full_height or plan.card[3], bake_card_qa.room_of(plan))
            if went == "next":
                set_locale("ar_EG", step["factor"])
                card_host.refresh("bake_maps")
                return .8
            missing = controls_out_of_view(active()) if went == "whole" else None
            bad = bake_card_qa.unclipped_hits(plan, region.width, region.height) if went == "whole" else None
            state["measured"]["relayout"] = dict(step, missing=missing, bad_hits=bad, went=went)
            if went != "unreachable":   # Too small for the whole card at Blender's floor: measured, not judged.
                checks["relayout_whole_after_scrolled_draws_every_control"] = \
                    went == "whole" and not missing and not bad and "bake" in actions(plan)
            capture("bake-card-10-arabic-relayout-%s.png" % went)
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic input; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
