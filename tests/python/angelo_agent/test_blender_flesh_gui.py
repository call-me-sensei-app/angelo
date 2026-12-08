# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh in the running app, in Director (2.3.0): the + menu's one click, the card, colliders and Undo.

Real default startup (Director). A bundled body (Body Female - Stylized) rigged by ``flesh_fixture_rig`` and posed
sitting, a seat under its thighs and a hand-sized ellipsoid on its right thigh (``flesh_scene``). The card is
answered with simulated clicks at its drawn rectangles.

Covered, with screenshots: the + menu's Rig group lists Flesh; its operator, with the body active and the seat and
hand selected, measures the body, adds the Flesh modifier right after the Armature with both as colliders and opens
the non-modal corner card; nothing is left inside the seat or the hand; Strength set to Strong moves the flesh more;
Collider influence set to Off reaches the modifier; a new pose updates the flesh live; Show hides and shows it; a
collider's row removes it and one Undo brings it back; Remove takes flesh off and one Undo brings it back. Observed,
not checked: playback frames per second with flesh off and on. Receipt: ``flesh-gui.json``.

Run through ``run_native_suites.py --gui --include test_blender_flesh_gui``.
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
import numpy as np
from mathutils.bvhtree import BVHTree

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-flesh-qa"))
OUT.mkdir(parents=True, exist_ok=True)
for name, folder in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"), ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(name, str(OUT / folder))   # run_native_suites sets them before the add-on starts.
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402
import qa_input  # noqa: E402  (a person's pointer: the one place a drag's path is made)
import qa_look  # noqa: E402  (interface language and scale, restored on exit)

# Where the card is on screen. Once card_host mirrors a card about its own rectangle in a right-to-left language
# (bugfix/v2.2.0-card-rtl-corner), qa_hit.CARD maps it; before that, the card mirrors about the region (PIXELS).
CARD_SURFACE = getattr(qa_hit, "CARD", qa_hit.PIXELS)

product_env.clear('DISABLE_DEFAULT_CHAT')
REPORT = OUT / "flesh-gui.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
started = time.monotonic()
phase_started = {}
BODY_FILE = "body_female_stylized.blend"
LANGUAGE = os.environ.get("ANGELO_FLESH_QA_LANGUAGE", "")   # The German / Arabic variants' locale; English otherwise.
# The 2x / 4x variants' Resolution Scale (Preferences > Interface): the card follows it (card_kit_fit; UI/UX audit
# FR-2 / PE-11, cards used to shrink to about 1x).
UI_SCALE = float(os.environ.get("ANGELO_FLESH_QA_SCALE", "0") or 0)


def log(*parts):
    print("ANGELO_FLESH_QA", *parts, flush=True)


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        details[name] = detail
    return bool(value)


def wait(phase, ready, limit=20.0):
    phase_started.setdefault(phase, time.monotonic())
    if ready():
        return True
    if time.monotonic() - phase_started[phase] > limit:
        raise TimeoutError(f"{phase}: timed out after {limit:.0f} s")
    return False


def main_window():
    return bpy.context.window_manager.windows[0]


def view3d():
    area = max((a for a in main_window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def override(**extra):
    area, region = view3d()
    return bpy.context.temp_override(window=main_window(), area=area, region=region, **extra)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def card():
    from angelo_agent import card_host
    shown = card_host.active_card()
    return shown if shown is not None and shown.kind == "flesh" else None


def hit(action, value=None):
    from angelo_agent import card_host
    plan = card_host._active.plan if card_host._active else None
    if plan is None:
        return None
    _area, region = view3d()
    rect = next((r for r, a, v in plan.hits if a == action and (value is None or v == value)), None)
    return qa_hit.point(CARD_SURFACE, region, rect) if rect else None


def card_host_plan():
    from angelo_agent import card_host
    return card_host._active.plan


def plan_scale():
    return card_host_plan().scale


def has(action, value=None):
    """Whether the card has the control ``(action, value)``, in its window or scrolled out of it (every control is in
    its focus order)."""
    plan = card_host_plan() if card() else None
    return plan is not None and any(a == action and (value is None or v == value) for a, v in plan.focus_order)


class NeedsScroll(Exception):
    """The control a phase clicks is not ready to click: scrolled out of the card's window (a large interface scale;
    the card was wheeled toward it), or the card was still moving (``press``). The phase runs again on the next tick."""


def press(action, value=None):
    """Clicks the card's control ``(action, value)``, as a person would: when the card scrolls and the control is out of
    its window, a wheel turn over the card first (down to its end, then up), then the phase runs again."""
    from angelo_agent import card_host
    # Clicked only where the card stood a tick ago too: a view just framed can move the card to another corner (it
    # covers least of the objects) between reading its rects and the click (a stale point missed the chevron).
    seen = (action, value, tuple(card_host_plan().card))
    if state.get("press_seen") != seen:
        state["press_seen"] = seen
        raise NeedsScroll(action)
    point = hit(action, value)
    if point is not None:
        click(point)
        state["press_seen"] = None
        return
    plan, ui = card_host_plan(), card_host._active.ui
    if not plan.scroll:
        raise LookupError("%s is not on the card" % (action,))
    key, box = next(iter(plan.scroll.items()))
    turns = state.setdefault("scroll_turns", {})
    turns[action] = turns.get(action, 0) + 1
    if turns[action] > 40:
        raise LookupError("%s not reached by scrolling" % (action,))
    # Sweeps for each control: down to the card's end, then up to its top, and so on.
    offset, up = ui.scroll.get(key, 0.0), state.setdefault("scroll_up", {}).get(action, False)
    if not up and offset >= box["content"] - box["visible"] - 1:
        up = True
    elif up and offset <= 1:
        up = False
    state["scroll_up"][action] = up
    _area, region = view3d()
    point = qa_hit.point(CARD_SURFACE, region, box["rect"])
    wheel = 'WHEELUPMOUSE' if up else 'WHEELDOWNMOUSE'
    main_window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=int(point[0]), y=int(point[1]))
    main_window().event_simulate(type=wheel, value='PRESS', x=int(point[0]), y=int(point[1]))
    state["scrolled"] = True
    raise NeedsScroll(action)


def drawn_card(plan):
    """The card's rect where it is drawn, region pixels (mirrored about the region before the RTL corner rule)."""
    from angelo_agent.ui_text import is_rtl
    drawn = plan.card
    if is_rtl() and CARD_SURFACE is qa_hit.PIXELS:
        _area, region = view3d()
        drawn = (region.width - drawn[0] - drawn[2],) + tuple(drawn[1:])
    return drawn


def click(xy):
    """A person's click (qa_input.stroke_path of one point: the pointer arrives, presses and releases there)."""
    qa_input.send(main_window(), qa_input.stroke_path([xy]))


def select_only(objects, active):
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in objects)
    bpy.context.view_layer.objects.active = active


def frame_on(objects, zoom=0):
    select_only(objects, objects[0])
    with override():
        bpy.ops.view3d.view_selected()
        if zoom:
            bpy.ops.view3d.zoom(delta=zoom)


def flesh(body):
    return next((m for m in body.modifiers if m.type == 'FLESH'), None)


def positions(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    obj.evaluated_get(depsgraph).to_mesh_clear()
    return (np.array(obj.matrix_world) @ np.c_[co.reshape(-1, 3), np.ones(len(co) // 3)].T).T[:, :3]


def inside(points, collider):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = collider.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    co = (np.array(collider.matrix_world) @ np.c_[co.reshape(-1, 3), np.ones(len(co) // 3)].T).T[:, :3]
    tree = BVHTree.FromPolygons(co.tolist(), [tuple(p.vertices) for p in mesh.polygons], all_triangles=False)
    collider.evaluated_get(depsgraph).to_mesh_clear()
    count = 0
    low, high = co.min(axis=0), co.max(axis=0)   # Outside the bounds a point level with a face's plane misreads.
    for p in points[np.all((points > low - 1e-4) & (points < high + 1e-4), axis=1)].tolist():
        found = tree.find_nearest(p)
        if found[0] is not None and np.dot(np.array(p) - np.array(found[0]), np.array(found[1])) < -1e-4:
            count += 1
    return count


def shown_flesh(body, on):
    modifier = flesh(body)
    modifier.show_viewport = on
    bpy.context.view_layer.update()
    return positions(body)


PLAY_SECONDS = 4.0


def on_frame(scene, depsgraph=None):
    state.setdefault("stamps", []).append(time.perf_counter())


def play(on):
    """Start playing with every frame evaluated and drawn; frames are stamped until ``stop_play``."""
    state["stamps"] = []
    bpy.context.scene.sync_mode = 'NONE'
    if on_frame not in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.append(on_frame)
    with override():
        bpy.ops.screen.animation_play()


def stop_play():
    """Observed, not checked: frames per second over the stamped frames (the first second left out)."""
    with override():
        bpy.ops.screen.animation_cancel(restore_frame=False)
    if on_frame in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.remove(on_frame)
    stamps = state.get("stamps", [])
    stamps = [t for t in stamps if t >= stamps[0] + 1.0] if stamps else []
    return round((len(stamps) - 1) / max(stamps[-1] - stamps[0], 1e-6), 1) if len(stamps) > 1 else 0.0


def finish(error=None):
    if state.get("look"):
        qa_look.restore(state.pop("look"))
    if error is not None:
        state.update(phase="failed", error=str(error), traceback=traceback.format_exc())
        log(state["traceback"])
    else:
        state.update(phase="complete", success=bool(checks) and all(checks.values()))
    state["seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    log(json.dumps({"phase": state["phase"], "success": state["success"],
                    "failed": [k for k, v in checks.items() if not v]}))
    bpy.ops.wm.quit_blender()


def tick():
    from angelo_agent import chat_destinations, director
    phase = state["phase"]
    try:
        if phase == "boot":
            import addon_utils
            if not addon_utils.check("angelo_agent")[1]:
                addon_utils.enable("angelo_agent", default_set=False, persistent=False)
            state["phase"] = "settle"
            return .5
        if phase == "settle":
            if not wait(phase, lambda: qa_boot.started() and any(a.type == 'VIEW_3D' for a in main_window().screen.areas),
                        limit=60):
                state["waiting_on"] = qa_boot.waiting_on()
                return .3
            check("runs_in_director", director.is_director(main_window()))
            if LANGUAGE or UI_SCALE:
                state["look"] = qa_look.apply(language=LANGUAGE or None, scale=UI_SCALE or None)
                if LANGUAGE:
                    details["language"] = LANGUAGE
                if UI_SCALE:
                    details["ui_scale"] = UI_SCALE
            feature = chat_destinations.feature("rig_flesh")
            check("plus_menu_rig_group_lists_flesh", feature is not None and feature.operator == "angelo.flesh"
                  and chat_destinations.PARENTS.get("rig_flesh") == chat_destinations.RIG_GROUP)
            import flesh_scene
            import flesh_fixture_rig as rigging
            for obj in list(bpy.context.scene.objects):
                if obj.type == 'MESH':
                    bpy.data.objects.remove(obj)
            with override():
                body = flesh_scene.load_body(BODY_FILE)
                rig = rigging.rig_body(body)
                flesh_scene.animate(rig)
                seat, hand = flesh_scene.colliders(body, rig)
            bpy.context.scene.frame_set(13)   # Sitting.
            state.update(body=body.name, rig=rig.name, seat=seat.name, hand=hand.name)
            frame_on([body])
            select_only([body, seat, hand], body)
            state["phase"] = "one_click"
            return .5
        body = bpy.data.objects.get(state.get("body", ""))
        seat = bpy.data.objects.get(state.get("seat", ""))
        hand = bpy.data.objects.get(state.get("hand", ""))
        if phase == "one_click":
            with override():   # What the + menu row runs (INVOKE_DEFAULT on its operator).
                bpy.ops.angelo.flesh('INVOKE_DEFAULT')
            state["phase"] = "card"
            return .5
        if phase == "card":
            from angelo_agent import card_host, grant_guard
            shown = card_host.active_card()
            details["card_wait"] = {"active": getattr(shown, "kind", None), "script_running": grant_guard.script_running(),
                                    "plan": bool(card_host._active and card_host._active.plan)}
            if not wait(phase, lambda: card() is not None and (has("strength", 2.0) or has("collapse"))):
                return .2
            state["phase"] = "opened_folded" if card().fold.folded else "card_open"
            return .2
        if phase == "opened_folded":   # No corner leaves the body in view: it opens folded (card_fold, CK-1).
            from angelo_agent import card_fold, card_keep_clear
            if "opened_folded" not in details:
                plan = card_host_plan()
                targets = card_keep_clear.targets_of(card().screen[1]) or [None]
                share = card_keep_clear.covered(drawn_card(plan), targets[0])
                title = " ".join(op[1] for op in plan.ops if op[0] == "text")
                details["opened_folded"] = {"covered": round(share, 3), "title": title}
                if not UI_SCALE:
                    check("folded_it_keeps_clear_of_the_body", share <= card_keep_clear.COVER_LIMIT, round(share, 3))
                check("the_folded_title_says_what_it_holds", card_fold.SEPARATOR.strip() in title
                      and seat.name in title and hand.name in title, title)
                capture("flesh-0-opened-folded.png")
            state["opened_folded"] = True
            press("move_card", "expand")   # A click on its title row opens it.
            state["phase"] = "card_open"
            return .4
        if phase == "card_open":
            if not wait(phase, lambda: card() is not None and has("strength", 2.0), limit=5):
                return .2
            check("card_is_non_modal", not card().modal)
            types = [m.type for m in body.modifiers]
            check("modifier_added_right_after_the_armature",
                  'FLESH' in types and types.index('FLESH') == types.index('ARMATURE') + 1, types)
            check("body_measured", body.data.attributes.get("flesh_thickness") is not None)
            names = sorted(o.name for o in flesh(body).collection.objects) if flesh(body).collection else []
            check("selected_objects_became_colliders", names == sorted([seat.name, hand.name]), names)
            plain, fleshed = shown_flesh(body, False), shown_flesh(body, True)
            counts = {c.name: (inside(plain, c), inside(fleshed, c)) for c in (seat, hand)}
            check("nothing_left_inside_the_colliders", all(a > 0 and b == 0 for a, b in counts.values()), counts)
            state["sitting"] = fleshed.tolist()
            from angelo_agent import card_kit_fit as kit_fit
            ui_scale = bpy.context.preferences.system.ui_scale   # The Resolution Scale times the display's.
            check("the_card_follows_the_interface_scale",
                  card_host_plan().scale >= kit_fit.FLOOR * ui_scale - 1e-3, [card_host_plan().scale, ui_scale])
            # It acts on the body: at 1x it opens covering at most card_keep_clear.COVER_LIMIT of the body on screen
            # (UI/UX audit CK-1), the 1024 x 700 window included. At 2x / 4x the view holds a half / a quarter as
            # much, less than the card: the share is recorded only. Rects are region pixels; the plan is drawn
            # mirrored in a right-to-left language.
            from angelo_agent import card_keep_clear
            drawn = drawn_card(card_host_plan())
            targets = card_keep_clear.targets_of(card().screen[1]) or [None] if card() else [None]
            share = card_keep_clear.covered(drawn, targets[0])
            details["body_covered"] = round(share, 3)
            if state.get("opened_folded"):
                # Opened by the person over the body: see-through while the pointer is elsewhere (card_fold).
                plan = card_host_plan()
                check("opened_over_the_body_it_peeks", plan.peek is not None or share <= card_keep_clear.COVER_LIMIT,
                      round(share, 3))
                _area, region = view3d()
                away = (region.x + 6, region.y + region.height - 6) if plan.card[0] > region.width / 2 else \
                    (region.x + region.width - 6, region.y + region.height - 6)
                main_window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=int(away[0]), y=int(away[1]))
                state["peek_pending"] = plan.peek is not None   # Read once the move is handled (the fold phase).
            elif not UI_SCALE:
                check("the_card_keeps_clear_of_the_body", targets[0] is not None and share <= card_keep_clear.COVER_LIMIT,
                      [round(share, 3), list(drawn), targets[0]])
            capture("flesh-1-set-up.png")
            frame_on([seat], zoom=1)
            capture("flesh-2-thighs-on-seat.png")
            frame_on([hand], zoom=2)
            capture("flesh-3-hand-on-thigh.png")
            frame_on([body])
            select_only([body], body)
            state["phase"] = "fold"
            return .4
        if phase == "fold":   # The card folds to its title bar and opens again (2.2.0 UI/UX audit, FL-7).
            if state.pop("peek_pending", False):
                from angelo_agent import card_draw, card_host
                check("see_through_while_the_pointer_is_elsewhere", card_draw.peeking(card_host_plan()),
                      [card_host._active.ui.pointer, list(card_host_plan().card)])
                capture("flesh-0b-peeking.png")
            state["full_height"] = card_host_plan().card[3]
            press("collapse")
            state["phase"] = "folded"
            return .4
        if phase == "folded":
            if not wait(phase, lambda: not has("strength", 2.0) and has("collapse"), limit=5):
                return .2
            # Folded, it is its title bar: the drag handle, the chevron and the x, nothing else (its title wraps at
            # 4x, where it says what the card holds).
            folded = card_host_plan()
            check("the_card_folds_to_its_title_bar", {a for _r, a, _v in folded.hits} == {"move_card", "collapse", "done"}
                  and folded.card[3] < state["full_height"], [folded.card[3], state["full_height"]])
            capture("flesh-10-folded.png")
            press("collapse")
            state["phase"] = "drag"
            return .4
        if phase == "drag":   # Dragged by its title bar, by small moves like a hand's, and let go.
            if not wait(phase, lambda: has("strength", 2.0) and hit("move_card") is not None, limit=5):
                return .2
            start, rect = hit("move_card"), card_host_plan().card
            state["drag_from"] = list(rect)
            window = main_window()
            # Toward the side with more room: it stops 8 px (times the scale) inside the view's top
            # (flesh_card.place_at) and above the asset shelf (Builder.place: Plan.inset plus the shelf gap).
            from angelo_agent import card_kit as kit
            _area, region = view3d()
            plan = card_host_plan()
            gap = getattr(kit, "SHELF_GAP", None) or __import__("angelo_agent.card_room", fromlist=["GAP"]).GAP
            floor = plan.inset + gap * plan.scale   # Builder.place keeps a card that far above the shelf or the bottom.
            # place_at keeps 8 px below the view's top; Builder.place keeps a card below the headers drawn over it.
            from angelo_agent import card_host
            top_inset = card_host._active.ui.top_inset
            top_margin = max(8 * plan.scale, top_inset + gap * plan.scale if top_inset else 0.0)
            # Along the axis with the most room. A card taller than its room stands at the view's top (Builder.place:
            # it shows as much as it can), so it has none up or down (4x) and goes sideways.
            # Sideways inside the free span between the side strips (card_room: centred, so fixed, when the card is
            # wider than the span with its margins), or the view less place_at's 8 px without strips.
            from angelo_agent import card_room
            span = card_room.usable(card_host._active.ui, plan.scale)
            margin = card_room.MARGIN * plan.scale if span else 8 * plan.scale
            lo, hi = (span[0], span[1]) if span else (0.0, float(region.width))
            fixed = span is not None and hi - lo < rect[2] + 2 * margin
            rooms = [(rect[1] - floor if not plan.full_height else 0.0, 1, -1),
                     (region.height - top_margin - rect[1] - rect[3], 1, 1),
                     (0.0 if fixed else rect[0] - lo - margin, 0, -1),
                     (0.0 if fixed else hi - margin - rect[0] - rect[2], 0, 1)]
            details["drag_rooms"] = [round(r[0], 1) for r in rooms] + [span]
            room, axis, way = max(rooms)
            state["drag_axis"], state["drag_by"] = axis, way * min(120, max(0.0, room))
            if abs(state["drag_by"]) < 4:
                details["drag_skipped"] = "the card fills the view: no room to drag it"
                state["phase"] = "tip"
                return .2
            # A person's drag (qa_input.drag_path): onto the title bar, press, past the drag threshold in small moves
            # still on it, then on in small moves, and let go; sent at once, as the card's modal drag follows each.
            dx, dy = (way, 0) if axis == 0 else (0, way)
            end = (start[0] + 120 * dx, start[1] + 120 * dy)
            qa_input.send(window, qa_input.drag_path(start, end, card_host_plan().scale))
            state["phase"] = "dragged"
            return .4
        if phase == "dragged":
            rect = card_host_plan().card
            from angelo_agent import card_host, flesh_card
            active = card_host._active
            details["drag_seen"] = {"anchor": flesh_card.SESSION["anchor"], "card": list(card_host_plan().card),
                                    "drag": repr(getattr(active, "drag", None)), "pointer": getattr(active, "pointer", None),
                                    "pressed": repr(active.ui.pressed) if active else None}

            def edge(card):   # Its left edge, or its top (the title bar), along the drag.
                return card[0] if state["drag_axis"] == 0 else card[1] + card[3]
            if not wait(phase, lambda: edge(card_host_plan().card) != edge(state["drag_from"]), limit=5):
                return .2
            check("the_card_follows_its_title_bar", abs(edge(rect) - edge(state["drag_from"]) - state["drag_by"]) < 2,
                  [list(rect), state["drag_from"], state["drag_axis"], state["drag_by"]])
            capture("flesh-11-dragged.png")
            state["phase"] = "tip"
            return .4
        if phase == "tip":   # The x names itself once the pointer rests on it (UI/UX audit FL-3).
            from angelo_agent import canvas_controls
            canvas_controls.last_tip = None
            # The x, not the Done button that shares its action: the topmost "done" control (region pixels, y up).
            x_button = max((r for r, a, _v in card_host_plan().hits if a == "done"), key=lambda r: r[1])
            point = qa_hit.point(CARD_SURFACE, view3d()[1], x_button)
            main_window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=int(point[0]), y=int(point[1]))
            state["phase"] = "tip_shown"
            return .4
        if phase == "tip_shown":
            from angelo_agent import canvas_controls
            if not wait(phase, lambda: canvas_controls.last_tip is not None, limit=5):
                return .2
            from angelo_agent import card_host, card_tips
            from angelo_agent.ui_text import iface_
            due = card_tips.due(card_host_plan(), card_host._active.ui)   # The tip shown now, and its control.
            tip = card_tips.text(due[1]) if due else None
            check("an_icon_button_names_itself", tip == iface_("Close"), [tip, repr(canvas_controls.last_tip)])
            capture("flesh-12-tooltip.png")
            state["phase"] = "strong_click"   # Clicked after the view is drawn again, where the card stands now.
            return .4
        if phase == "strong_click":
            press("strength", 2.0)
            state["phase"] = "strong"
            return .4
        if phase == "strong":
            if not wait(phase, lambda: abs(flesh(body).strength - 2.0) < 1e-4, limit=5):
                return .2
            stronger = positions(body)
            check("strength_two_moves_the_flesh_more", np.abs(stronger - np.array(state["sitting"])).max() > 1e-4)
            if not has("influence", 0.0) and has("colliders_open"):
                press("colliders_open")   # The compact card: the contact settings sit behind the colliders row.
                return .4
            press("influence", 0.0)
            state["phase"] = "no_ring"
            return .4
        if phase == "no_ring":
            if not wait(phase, lambda: flesh(body).collider_influence == 0.0, limit=5):
                return .2
            check("influence_off_reaches_the_modifier", True)
            capture("flesh-4-influence-off.png")
            press("influence", 1.0)
            state["before_pose"] = positions(body).tolist()
            bpy.context.scene.frame_set(25)   # Standing up again: a new pose.
            state["phase"] = "repose"
            return .4
        if phase == "repose":
            if "reposed" not in state:   # Once: the phase runs again while the card scrolls to Show.
                after = positions(body)
                check("a_new_pose_updates_the_flesh_live", np.abs(after - np.array(state["before_pose"])).max() > 1e-3)
                bpy.context.scene.frame_set(13)
                state["reposed"] = True
            press("show")
            state["phase"] = "hidden"
            return .4
        if phase == "hidden":
            if not wait(phase, lambda: not flesh(body).show_viewport, limit=5):
                return .2
            capture("flesh-5-hidden.png")
            press("show")
            state["phase"] = "drop_hand"
            return .4
        if phase == "drop_hand":
            if has("colliders_open"):   # The compact card (a short view): open the collider list.
                check("short_view_gets_the_compact_card", True)
                press("colliders_open")
                return .4
            if not wait(phase, lambda: flesh(body).show_viewport and has("drop_collider", (body.session_uid, hand.session_uid)),
                        limit=5):
                return .2
            press("drop_collider", (body.session_uid, hand.session_uid))
            state["phase"] = "dropped"
            return .4
        if phase == "dropped":
            if not wait(phase, lambda: hand.name not in flesh(body).collection.objects, limit=5):
                return .2
            check("a_collider_row_removes_it", True)
            capture("flesh-6-one-collider.png")
            select_only([hand], hand)   # The removed hand selected again: Add Selected (1).
            state["phase"] = "add_offered"
            return .4
        if phase == "add_offered":
            if not wait(phase, lambda: has("add_selected") and has("drop_collider", (body.session_uid, seat.session_uid)),
                        limit=5):
                return .2
            check("a_selected_object_is_offered_as_a_collider", True)
            capture("flesh-6b-add-selected-offered.png")
            press("add_selected")   # The real click: the hand presses again, one step to undo.
            state["phase"] = "added_selected"
            return .4
        if phase == "added_selected":
            if not wait(phase, lambda: hand.name in flesh(body).collection.objects and not has("add_selected"),
                        limit=5):
                return .2
            check("add_selected_click_adds_the_selection", True)
            with override():
                bpy.ops.ed.undo()   # Back to the hand removed, by its own step.
            state["phase"] = "add_undone"
            return .4
        if phase == "add_undone":
            body = bpy.data.objects.get(state["body"])
            hand, seat = bpy.data.objects.get(state["hand"]), bpy.data.objects.get(state["seat"])
            if card() is None and body is not None and "add_reopened" not in state:
                # Should Undo close the card, it opens again on the same body without a Setup step of its own (the
                # two Undo steps below must be the two collider rows).
                state["add_reopened"] = True
                from angelo_agent import flesh as flesh_ops
                flesh_ops.open_card([body], main_window().session_uid, bpy.context.scene)
            if not wait(phase, lambda: body is not None and hand.name not in flesh(body).collection.objects
                        and has("drop_collider", (body.session_uid, seat.session_uid)), limit=5):
                return .2
            check("one_undo_takes_the_added_selection_back", True)
            press("drop_collider", (body.session_uid, seat.session_uid))
            state["phase"] = "no_colliders"
            return .4
        if phase == "no_colliders":
            if not wait(phase, lambda: len(flesh(body).collection.objects) == 0 and not has("influence", 1.0),
                        limit=5):
                return .2
            check("no_collider_hides_the_contact_choice", True)
            capture("flesh-7-no-colliders-add-selected.png")
            with override():
                bpy.ops.ed.undo()
                bpy.ops.ed.undo()
            body = bpy.data.objects.get(state["body"])
            check("one_undo_each_brings_the_colliders_back",
                  body is not None and {state["hand"], state["seat"]} <= set(flesh(body).collection.objects.keys()))
            state["phase"] = "delete_collider"
            return .5
        if phase == "delete_collider":
            # Blender's own Delete with Flesh on throughout: the seat stays in the collider collection (it is one of
            # its users) but leaves the scene, and the dent it made must go at once, not at the next pose change.
            seat_obj = bpy.data.objects.get(state["seat"])
            state["dented"] = positions(body).tolist()
            select_only([seat_obj], seat_obj)
            with override():
                bpy.ops.object.delete()
                bpy.ops.ed.undo_push(message="Delete")   # A script's operator call pushes no step of its own.
            state["phase"] = "seat_deleted"
            return .4
        if phase == "seat_deleted":
            dented = np.array(state["dented"])
            if not wait(phase, lambda: np.abs(positions(body) - dented).max() > 1e-4, limit=10):
                return .2
            check("deleting_a_collider_lifts_its_dent_at_once", True)
            state["lifted"] = positions(body).tolist()
            with override():
                bpy.ops.ed.undo()
            state["phase"] = "delete_undone"
            return .4
        if phase == "delete_undone":
            body = bpy.data.objects.get(state["body"])
            dented, lifted = np.array(state["dented"]), np.array(state["lifted"])
            if not wait(phase, lambda: body is not None and np.abs(positions(body) - lifted).max() > 1e-4 and
                        np.abs(positions(body) - dented).max() < 1e-4, limit=10):
                details["after_undo"] = [float(np.abs(positions(body) - lifted).max()),
                                         float(np.abs(positions(body) - dented).max())] if body else None
                return .2
            check("undoing_the_delete_brings_the_dent_back", True)
            state["phase"] = "remove"
            return .5
        if phase == "remove":
            if card() is None:   # Undo reloads the file state; the card follows its bodies by name.
                select_only([body], body)
                with override():
                    bpy.ops.angelo.flesh('INVOKE_DEFAULT')
            if not wait(phase, lambda: card() is not None):
                return .2
            if state.get("scrolled"):   # At 4x the card scrolls: every control so far was reached by the wheel.
                check("a_scrolling_card_reaches_its_controls", True)
            press("remove")
            state["phase"] = "removed"
            return .4
        if phase == "removed":
            if not wait(phase, lambda: card() is None, limit=5):
                return .2
            check("remove_takes_flesh_off", flesh(body) is None and body.data.attributes.get("flesh_thickness") is None)
            capture("flesh-8-removed.png")
            # The card with nothing set up (its body gone while it was open): it asks for a posed mesh.
            from angelo_agent import flesh as flesh_ops
            flesh_ops.open_card([], main_window().session_uid)
            state["phase"] = "no_body"
            return .4
        if phase == "no_body":
            if not wait(phase, lambda: card() is not None and has("done") and not has("strength", 1.0),
                        limit=5):
                return .2
            capture("flesh-9-no-body.png")
            press("done")
            with override():
                bpy.ops.ed.undo()
            body = bpy.data.objects.get(state["body"])
            check("one_undo_brings_flesh_back", body is not None and flesh(body) is not None)
            state["phase"] = "playback"
            return .5
        if phase == "playback":
            frame_on([body])
            details["vertices"] = len(body.data.vertices)
            play(True)
            state["phase"] = "played_on"
            return PLAY_SECONDS
        if phase == "played_on":
            details["playback_fps_flesh_on"] = stop_play()
            flesh(body).show_viewport = False
            play(False)
            state["phase"] = "played_off"
            return PLAY_SECONDS
        if phase == "played_off":
            details["playback_fps_flesh_off"] = stop_play()
            flesh(body).show_viewport = True
            finish()
            return None
    except NeedsScroll:
        return .3
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=1.0)
