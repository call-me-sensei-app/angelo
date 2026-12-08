# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A corner card in a real window stands in the same corner in English and Arabic, clear of the toolbar, the sidebar,
Adjust Last Operation and the asset shelf's pills, and a person's aimed click where it is drawn grants (``card_room``;
doc/angelo/ui_kit.rst, "Cards over the 3D view").

Real default (Director) startup. The 3D view shows its toolbar and sidebar, Alt+G pressed over the view (Clear
Location) leaves Adjust Last Operation, and Object mode's shelf shows its Media Studio and Generation Flows pills. A
notice card whose button grants (``grants``, as the review card's Accept) is shown through ``card_host`` in en_US,
ar_EG, and ar_EG at interface scale 2 (the narrow window). For each: the card's drawn rectangle (``plan.card``: mirrored
about itself, it is drawn where it is laid out) overlaps none of what is drawn over the view (read from the view's
regions and ``asset_shelf_add.places``, as a person sees them); in Arabic the axis it is drawn about is its own
(``axis == 2 x + w``), so it is drawn where it is laid out; the rectangle drawn on screen is the same in English and
Arabic; and an aimed click on its button where it is drawn (``qa_hit.CARD``) reaches ``on_action`` inside C's grant
scope (``grant_authority.granting()``), which only the ticket C mints for a press on its consent region opens: with no
ticket the click would still run (``grant_hints.answer``), so reaching ``on_action`` alone proves nothing about C. In
Arabic a press first at the button's mirror image across the view (where it stood before ``card_room``), at a point
Blender gives the view (``Area.region_at``), must not reach it, and at least one run makes that press. A card the view
has no room for is handed to the chat (2x in the narrow window): a press on the composer off the card and a typed key
reach the chat (its composer sees the click, its input the key, and the draft takes it where the field takes typing),
the card stays shown and unacted, and the aimed click on the card is still the card's (the card-rtl review, SHOULD-2).
Last, a modal
card: a press inside an overlapping region's rectangle where Blender gives it to the view (the toolbar's column below
its tools, say) leaves the selection as it was (the review of e7d89c4, SHOULD-1). Screenshots of each. Run through
``run_native_suites.py --gui --include test_blender_card_rtl_corner_gui``; check ``card-rtl-corner-gui.json`` for
``success`` and ``phase == "complete"``.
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
import qa_hit  # noqa: E402
import qa_input  # noqa: E402
import qa_look  # noqa: E402  (the language/scale steps restore the look the run started in)

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it.
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-card-rtl-corner-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "card-rtl-corner-gui.json"
LANGUAGES = (("en_US", 1.0), ("ar_EG", 1.0), ("ar_EG", 2.0))
EPS = 0.5
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "shown": {},
         "fixture": "Default startup, synthetic input; no account, network or inference"}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    from angelo_agent import card_host
    if card_host._active is not None:
        return next(a for a in window().screen.areas if a.session_uid == card_host._active.area)
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def region_of(area, kind='WINDOW'):
    return next((r for r in area.regions if r.type == kind), None)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CARD_RTL_CORNER_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=60):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def overlays(area, region):
    """What is drawn over the view as a person sees it, in region pixels: every region Blender draws over it (the
    toolbar, sidebar, header, tool header, Adjust Last Operation...: ``view_overlap``) and the shelf's pills."""
    from angelo_agent import asset_shelf_add, view_overlap
    found = {}
    for kind, rect in view_overlap.over(area, region):   # Blender's own regions: never mirrored.
        found[kind] = rect
    placed = asset_shelf_add.places.get(area.session_uid)
    for action, (x, y, w, h) in (placed[1] if placed else ()):
        found["pill_" + action] = qa_hit.from_window_rect(qa_hit.RAW, region, (x, y, w, h))
    return found


def overlaps(a, b):
    return (a[0] < b[0] + b[2] - EPS and a[0] + a[2] > b[0] + EPS
            and a[1] < b[1] + b[3] - EPS and a[1] + a[3] > b[1] + EPS)


def routed_free(area, region, rect, avoid):
    """A window point inside ``rect`` (region pixels) whose press Blender gives to ``region`` itself
    (``Area.region_at``: an overlapping region's empty part is the view's) and that lies on none of ``avoid``
    (the card, the shelf's pills, which the view draws itself): nearest the middle, or None."""
    x0, y0, w, h = rect
    points = sorted(((x0 + w * fx, y0 + h * fy) for fx in (.1, .3, .5, .7, .9) for fy in (.1, .3, .5, .7, .9)),
                    key=lambda p: abs(p[0] - x0 - w / 2) + abs(p[1] - y0 - h / 2))
    for px, py in points:
        if not (0 <= px < region.width and 0 <= py < region.height):
            continue
        if any(r[0] - 2 <= px <= r[0] + r[2] + 2 and r[1] - 2 <= py <= r[1] + r[3] + 2 for r in avoid):
            continue
        x, y = qa_hit.ipoint(qa_hit.RAW, region, (px, py, 1, 1))
        hit = area.region_at(x, y)
        if hit is not None and hit.session_uid == region.session_uid:
            return x, y
    return None


def overlap_gap(area, region, avoid):
    """``(type, window point)``: a point inside the rectangle of a region drawn over the view (the transparent
    header, the toolbar's column below its tools, the sidebar below its panels) that Blender nonetheless gives the
    view (``Area.region_at``), off ``avoid``; None when no such region shows. Taking the whole rectangle as the
    region's let a modal card pass such a press to the view behind its scrim (the review of e7d89c4, SHOULD-1)."""
    from angelo_agent import view_overlap
    for kind, rect in sorted(view_overlap.over(area, region), key=lambda item: item[0] != 'HEADER'):
        point = routed_free(area, region, rect, avoid)
        if point is not None:
            return kind, point
    return None


def projected(area, region, obj):
    """``obj``'s bounds as the view draws them (region pixels: its box's corners through the view), or None."""
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from mathutils import Vector
    space = area.spaces.active
    points = [location_3d_to_region_2d(region, space.region_3d, obj.matrix_world @ Vector(c)) for c in obj.bound_box]
    points = [p for p in points if p is not None]
    if not points:
        return None
    xs, ys = [p.x for p in points], [p.y for p in points]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def make_card(modal=False):
    from angelo_agent import update_card

    class GrantNotice(update_card.NoticeCard):   # A corner card whose button grants, like the review card's Accept.
        kind, grants = "rtl_corner_probe", frozenset({"ok"})

    GrantNotice.modal = modal   # A modal one (its scrim over the view) for the header-leak phase.

    def acted(action, host):
        from angelo_agent import grant_authority
        state.setdefault("acted", []).append(action)
        state.setdefault("granting", []).append(grant_authority.granting())   # True only in C's ticket scope.
        host.close("done")
    return GrantNotice("info", "Corner card", "Where does this card stand, and does its button take a click?",
                       (("ok", "Take it", "primary"),), on_action=acted)


def tick():
    try:
        assert time.monotonic() - started < 420, "Card RTL corner fixture timed out in " + state["phase"]
        from angelo_agent import card_host, card_room, director
        checks, phase = state["checks"], state["phase"]
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            area = view3d()
            space = area.spaces.active
            space.show_region_toolbar, space.show_region_ui = True, True
            region = region_of(area)
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.mesh.primitive_cube_add(size=0.5, location=(3, 0, 0))
            # Adjust Last Operation shows for an operator a person runs: Alt+G (Clear Location) over the view, between
            # the toolbar and the sidebar (in a 1024 x 700 window the sidebar covers the view's right half).
            lo, hi = 0.0, float(region.width)
            for other in area.regions:
                if other.type in {'TOOLS', 'UI'} and other.width > 1 and other.height >= region.height / 2:
                    left, right = other.x - region.x, other.x + other.width - region.x
                    lo, hi = (max(lo, right), hi) if left <= 1 else (lo, min(hi, left))
            x, y = qa_hit.ipoint(qa_hit.RAW, region, ((lo + hi) / 2, region.height * 0.5, 1, 1))
            window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
            window().event_simulate(type='G', value='PRESS', alt=True, x=x, y=y)
            window().event_simulate(type='G', value='RELEASE', alt=True, x=x, y=y)
            state["phase"] = "hud"
            return .5
        if phase == "hud":
            if not wait(lambda: "HUD" in overlays(view3d(), region_of(view3d())), limit=20):
                return .2
            checks["adjust_last_operation_shown"] = True
            state["phase"], state["language"], state["look"] = "language", 0, qa_look.current()
            return .5
        if phase == "language":
            if state["language"] >= len(LANGUAGES):
                qa_look.restore(state["look"])   # The variant's own look, never a fixed English.
                shown = state["shown"]
                # Where each is drawn on screen (``drawn_card``: through the axis it was drawn about), not where it
                # was laid out: the layout was the same in both directions before card_room too.
                en, ar = shown.get("en_US", {}).get("drawn_card"), shown.get("ar_EG", {}).get("drawn_card")
                checks["same_corner_drawn_in_english_and_arabic"] = en is not None and ar is not None and all(
                    abs(a - b) <= 1 for a, b in zip(en, ar))
                # The old spot was pressed in at least one Arabic run, or in every one it lay under a region Blender
                # draws over the view (it routes a press there to that region: never the card's, view_overlap.owns),
                # on the card itself, or the card stood over another area; any other skip fails, never silently (each
                # is recorded with its reason).
                # The old spot was pressed in at least one Arabic run: at a point of it Blender gives the view
                # (``Area.region_at``), off the card and the pills; a run without one records why.
                checks["a_press_where_it_stood_before_ran"] = state.get("old_spot_runs", 0) > 0
                state["phase"] = "modal"
                return .2
            code, scale = LANGUAGES[state["language"]]
            qa_look.apply(language=code, scale=scale)
            card_host.request(make_card())
            card_host.pump(lambda: True)
            state["phase"] = "card"
            return .6
        if phase == "card":
            if not wait(lambda: card_host.is_active("rtl_corner_probe") and card_host._active.plan is not None):
                card_host.pump(lambda: True)
                return .2
            code, scale = LANGUAGES[state["language"]]
            name = code + ("-narrow" if scale > 1 else "")
            area = view3d()
            region = region_of(area)
            plan = card_host._active.plan
            card = [round(v, 1) for v in plan.card]
            found = overlays(area, region)
            ui = card_host._active.ui
            room = card_room.span(ui)
            hit = next((rect for rect, action, _value in plan.hits if action == "ok"), None)
            if hit is None:   # Too short for its heading, actions and a row: it scrolls whole, its button at the end
                wheels = state["wheels"] = state.get("wheels", 0) + 1   # (card_kit_fit): turn the wheel, as a
                assert wheels <= 40, "Take it never came into reach by scrolling the card"   # person would.
                x, y = qa_hit.ipoint(qa_hit.CARD, region, plan.card)
                window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
                window().event_simulate(type='WHEELDOWNMOUSE', value='PRESS', x=x, y=y)
                return .3
            state["scrolled_to_" + name] = state.pop("wheels", 0)
            drawn = qa_hit.rect(qa_hit.CARD, region, hit)
            record = {"card": card, "region": [region.width, region.height], "overlays": found, "room": room,
                      "covers": list(ui.covers), "axis": card_host._active.axis, "ok_drawn": drawn, "host": area.type,
                      "hud_shown": "HUD" in found, "pills_shown": any(k.startswith("pill_") for k in found)}
            state["shown"][name] = record
            capture("card-rtl-corner-%s.png" % name)
            clear = [kind for kind, rect in found.items() if overlaps(plan.card, rect)]
            record["over"] = clear
            # Wherever it shows (the 3D view, or the area with room when the view has none: card_host_area), nothing
            # Blender draws over its area covers it.
            checks["clear_of_what_is_drawn_over_the_view_" + name] = not clear
            # The span the card measured is the one between the side strips the view shows (at least half its height,
            # against an edge): None with no strip, or when they leave nothing between them.
            lo, hi = 0.0, float(region.width)
            for x, _y, w, h in found.values():
                if h >= region.height / 2 and x <= 1:
                    lo = max(lo, x + w)
                elif h >= region.height / 2 and x + w >= region.width - 1:
                    hi = min(hi, x)
            seen = None if (lo, hi) == (0.0, float(region.width)) or lo >= hi else (lo, hi)
            record["seen_span"], record["span"] = seen, list(ui.room) if ui.room else None
            checks["room_measured_" + name] = (ui.room is None) if seen is None else (
                ui.room is not None and all(abs(a - b) <= 1 for a, b in zip(ui.room, seen)))
            left, width = plan.card[0], plan.card[2]
            checks["inside_the_view_" + name] = left >= -EPS and left + width <= region.width + EPS
            shown = qa_hit.rect(qa_hit.CARD, region, plan.card)   # The card where it is drawn, window pixels.
            record["drawn_card"] = [round(v, 1) for v in qa_hit.from_window_rect(qa_hit.RAW, region, shown)]
            checks["ok_drawn_inside_the_card_" + name] = (
                shown[0] - EPS <= drawn[0] and drawn[0] + drawn[2] <= shown[0] + shown[2] + EPS)
            rtl = code.startswith("ar")
            axis = card_host._active.axis
            if rtl:   # Drawn about its own centre: on screen exactly where it is laid out.
                checks["drawn_where_laid_out_" + name] = axis is not None and abs(axis - (2 * left + width)) <= EPS
            state["acted_before"] = len(state.get("acted", []))
            # Before card_room, a right-to-left card was mirrored across the whole view. Its button's image there:
            # pressed first, it must reach nothing (pressed only where nothing else is drawn, and away from the card).
            old = (region.width - hit[0] - hit[2], hit[1], hit[2], hit[3])
            avoid = [plan.card] + [rect for kind, rect in found.items() if kind.startswith("pill_")]
            point = routed_free(area, region, old, avoid) if rtl and area.type == 'VIEW_3D' else None
            record["old_spot"], record["old_spot_point"] = list(old), point
            if rtl and point is None:   # Recorded, never silent: the run's check needs at least one press.
                state.setdefault("old_spot_skips", []).append((name, area.type, [
                    kind for kind, rect in found.items() if overlaps(old, rect)]))
            if point is not None:
                qa_input.press(window(), *point)
                state["phase"], state["old_sent"] = "old_spot", None
                return .4
            state["phase"] = "chat_input" if area.type != 'VIEW_3D' else "aim"
            return .1
        if phase == "chat_input":   # Handed to the chat (no room in the view): a press and keys off it are the chat's.
            from angelo_agent import chat_composer, chat_view
            area = view3d()
            view = chat_view._views.get(area.session_uid, {})
            if not wait(lambda: view.get("composer") is not None, limit=20):
                return .2
            chat_composer.set_draft(area.spaces.active.history[-1], "", 0)
            box = qa_input.chat_rect(area, view["composer"], rtl=False)
            card = qa_hit.rect(qa_hit.CARD, region_of(area), card_host._active.plan.card)
            state["chat_composer"], state["chat_card"] = list(box), list(card)
            checks["the_composer_stays_clear_of_a_card_handed_to_the_chat"] = not overlaps(box, card)
            state["chat_point"] = (int(box[0] + box[2] / 2), int(box[1] + box[3] / 2))
            state["chat_clicks"] = view.get("composer_clicks")
            qa_input.press(window(), *state["chat_point"])   # Off the card: the composer takes it (chat_view).
            state["phase"], state["chat_sent"] = "chat_key", None
            return .4
        if phase == "chat_key":   # The press is delivered after a real move (qa_input.press): then the keys.
            state["chat_sent"] = state["chat_sent"] or time.monotonic()
            if time.monotonic() - state["chat_sent"] < 1.0:
                return .2
            from angelo_agent import chat_view
            area, region = view3d(), region_of(view3d())
            view = chat_view._views.get(area.session_uid, {})
            x, y = state["chat_point"]
            state["chat_pressed"] = view.get("composer_clicks") != state["chat_clicks"]   # The composer saw it.
            state["chat_card_takes_key"] = card_host.takes_keys(area.session_uid,
                                                                *qa_hit.from_window(qa_hit.RAW, region, x, y))
            state["chat_serial"], state["chat_types"] = view.get("input_serial", 0), not view.get("composer_hidden")
            window().event_simulate(type='Q', value='PRESS', unicode="q", x=x, y=y)
            window().event_simulate(type='Q', value='RELEASE', x=x, y=y)
            state["phase"], state["chat_sent"] = "chat_typed", None
            return .4
        if phase == "chat_typed":
            state["chat_sent"] = state["chat_sent"] or time.monotonic()
            if time.monotonic() - state["chat_sent"] < 1.0:
                return .2
            code, scale = LANGUAGES[state["language"]]
            name = code + ("-narrow" if scale > 1 else "")
            from angelo_agent import chat_view
            view = chat_view._views.get(view3d().session_uid, {})
            draft = view3d().spaces.active.history[-1].body   # The composer's draft (chat_composer.set_draft).
            state["chat_draft"], state["chat_runs"] = draft, state.get("chat_runs", 0) + 1
            # The chat's own input saw the key (its serial moves for each event it handles); it lands in the draft
            # where the field takes typing (with no account connected it waits: Tab and Return choose a connect
            # option, chat_view's composer_hidden, by design since 1.0.5).
            keys_reached = view.get("input_serial", 0) >= state["chat_serial"] + 2 and not state["chat_card_takes_key"]
            checks["a_press_and_a_key_off_a_card_handed_to_the_chat_reach_the_chat_" + name] = (
                state["chat_pressed"] and keys_reached and (not state["chat_types"] or "q" in (draft or ""))
                and card_host.is_active("rtl_corner_probe") and len(state.get("acted", [])) == state["acted_before"])
            capture("card-rtl-corner-chat-%s.png" % name)
            state["phase"] = "aim"   # Then a press on the card: the card's (an_aimed_click_where_it_is_drawn_grants).
            return .1
        if phase == "old_spot":   # The press went out (after_clicks holds the tick until it has): give it time to land.
            state["old_sent"] = state["old_sent"] or time.monotonic()
            if time.monotonic() - state["old_sent"] < 1.5:
                return .2
            code, scale = LANGUAGES[state["language"]]
            name = code + ("-narrow" if scale > 1 else "")
            from angelo_agent import card_host_input, grant_authority, grant_guard
            ticket = grant_authority.available() and grant_authority.GUARD.peek(
                card_host_input.PREFIX + "ok", grant_guard.value_digest(None))   # C minted nothing there either.
            state["old_spot_runs"] = state.get("old_spot_runs", 0) + 1
            checks["a_press_where_it_stood_before_reaches_nothing_" + name] = (
                len(state.get("acted", [])) == state["acted_before"] and card_host.is_active("rtl_corner_probe")
                and not ticket)
            state["phase"] = "aim"
            return .1
        if phase == "aim":
            if not card_host.is_active("rtl_corner_probe"):   # The press above closed it: the check has failed.
                state["language"] += 1
                state["phase"] = "language"
                return .6
            hit = next(rect for rect, action, _value in card_host._active.plan.hits if action == "ok")
            qa_input.aim(window(), lambda: qa_hit.rect(qa_hit.CARD, region_of(view3d()), hit),
                         ready=lambda: card_host._active is not None and card_host._active.arming is not None
                         and card_host._active.arming.key_armed(("ok", None)))
            state["phase"] = "clicked"
            return .4
        if phase == "clicked":
            code, scale = LANGUAGES[state["language"]]
            name = code + ("-narrow" if scale > 1 else "")
            if not wait(lambda: len(state.get("acted", [])) > state["acted_before"], limit=40):
                return .2
            checks["an_aimed_click_where_it_is_drawn_grants_" + name] = (
                state["acted"][-1] == "ok" and state["granting"][-1] is True)
            state["language"] += 1
            state["phase"] = "language"
            return .6
        if phase == "modal":
            # A modal card's scrim takes every press Blender gives the view, including one inside an overlapping
            # region's rectangle where it draws nothing (``Area.region_at``): it must neither reach the view (a
            # click on nothing deselects everything) nor pass to that region (the review of e7d89c4, SHOULD-1).
            if not state.get("modal_shown"):
                cube = bpy.context.view_layer.objects.active or bpy.context.view_layer.objects[0]
                for obj in bpy.context.view_layer.objects:
                    obj.select_set(obj is cube)
                state["selected_before"] = sorted(o.name for o in bpy.context.selected_objects)
                state["cube"] = cube.name
                card_host.request(make_card(modal=True))
                card_host.pump(lambda: True)
                state["modal_shown"] = True
                return .6
            if not wait(lambda: card_host.is_active("rtl_corner_probe") and card_host._active.plan is not None):
                card_host.pump(lambda: True)
                return .2
            area = view3d()
            region = region_of(area)
            # Never on the selected cube: a press there selects it again, and the check below would pass with the
            # press reaching the view (the break-it review of e959718f024, SHOULD-3). Off it, a press the view got
            # deselects the cube.
            cube = projected(area, region, bpy.data.objects[state["cube"]])
            found = overlap_gap(area, region, [card_host._active.plan.card] + ([cube] if cube else []))
            state["cube_on_screen"] = cube
            state["overlap_gap"] = found
            state["overlapping"] = [(r.type, getattr(r, "is_overlapping", None), r.width, r.height)
                                    for r in area.regions]
            checks["a_region_drawn_over_the_view_has_a_part_blender_gives_the_view"] = found is not None
            if found is None:
                card_host.close("done")
                state["phase"] = "done"
                return .2
            qa_input.press(window(), *found[1])
            state["phase"], state["modal_sent"] = "modal_pressed", None
            return .4
        if phase == "modal_pressed":
            state["modal_sent"] = state["modal_sent"] or time.monotonic()
            if time.monotonic() - state["modal_sent"] < 1.5:
                return .2
            after = sorted(o.name for o in bpy.context.selected_objects)
            state["selected_after"] = after
            checks["a_press_there_stays_with_a_modal_card"] = (
                bool(state["selected_before"]) and after == state["selected_before"])
            checks["the_press_was_off_the_selected_cube"] = state["cube_on_screen"] is not None
            if card_host.is_active("rtl_corner_probe"):
                card_host.close("done")
            state["phase"] = "done"
            return .2
        if phase == "done":
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
