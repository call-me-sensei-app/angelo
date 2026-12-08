# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit card in the running app: the + menu row, panels on a hull, Undo, cables between two poles, the kit.

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. Checked against doc/angelo/detail_kit.rst, "The card": the chat bar's + menu > Model > Detail Kit opens
the card on the active mesh's Panels page; Top faces and Many greebles chosen by clicks; Add panels puts one Angelo
Panels modifier on the hull (panels and greebles in its receipt, the mesh's geometry unchanged) and the 3D view shows
it; one Undo takes the modifier away; with two poles selected the card opens on Cables, 3 chosen, Add cables makes
one new object with three runs whose ends are at the poles; the Node groups page adds the kit's six asset groups.

Run through ``run_native_suites.py --gui --include test_blender_detail_card``; check ``detail-card.json`` for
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
import qa_hit  # noqa: E402  (window pixels of a surface's points: scale and right to left)
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "detail-card.json"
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


def view3d_pixels(path):
    """The largest 3D view's pixels in a window screenshot, sampled every 4 pixels (vision: did it change)."""
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = image.pixels[:]
    finally:
        bpy.data.images.remove(image)
    sx, sy = width / window().width, height / window().height
    x0, y0, x1, y1 = (int(area.x * sx), int(area.y * sy), int((area.x + area.width) * sx),
                      int((area.y + area.height) * sy))
    return [tuple(round(pixels[(y * width + x) * 4 + c], 2) for c in range(3))
            for y in range(y0, y1, 4) for x in range(x0, x1, 4)]


def changed(before, after):
    a, b = view3d_pixels(before), view3d_pixels(after)
    return sum(p != q for p, q in zip(a, b)) / max(1, len(b))


def press(x, y):
    import qa_input
    qa_input.press(window(), x, y)


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def at(rect):
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    return chat_point(chat()[1], rect)


def card_hit(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for rect, name, found in reversed(active.plan.hits):
        if name == action and (value is None or found == value):
            return qa_hit.point(qa_hit.PIXELS, region, rect)
    raise AssertionError("No %s %s on the card" % (action, value))


def hit_ready(action, value=None):
    """Whether the card has drawn the control a press needs (a page or choice redraws it after the click is handled:
    a fixed delay before the next press raced the redraw on a loaded machine)."""
    try:
        card_hit(action, value)
        return True
    except (AssertionError, StopIteration, AttributeError):
        return False


def card():
    from angelo_agent import card_host
    return card_host.active_card()


def card_ready():
    from angelo_agent import card_host
    return card_host.is_active("detail_kit") and card_host._active.plan is not None


def build_scene():
    """A hull (a stretched box, never seen while the kit was built) and two poles four metres either side."""
    for obj in list(bpy.context.scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))
    hull = bpy.context.active_object
    hull.name, hull.scale = "Hull", (3.0, 1.6, 0.8)
    for x in (-4.0, 4.0):
        bpy.ops.mesh.primitive_cylinder_add(radius=0.1, depth=3.0, location=(x, 2.5, 1.5))
        bpy.context.active_object.name = "Pole " + ("L" if x < 0 else "R")
    bpy.ops.object.select_all(action='DESELECT')
    hull.select_set(True)
    bpy.context.view_layer.objects.active = hull
    # Scripted edits push no undo step; without this baseline one Ctrl+Z after Add rewinds past the scene itself.
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo_push(message="Detail QA scene")
    return hull


def geometry(obj):
    from angelo_agent import detail_system
    return detail_system.mesh_digest(obj.data)


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DETAIL_CARD", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def receipt(obj, modifier):
    return json.loads(obj.modifiers[modifier].node_group["angelo_detail_receipt"])


def _plus(phase):
    """Walk the + menu to the Detail Kit row (inside Model) and click it; True once clicked."""
    if not wait(phase, lambda: qa_plus_menu.is_open(view()), limit=6):
        return False
    kind, rect = qa_plus_menu.step(view(), "popup_add_open", "detail_kit")
    if kind in ("open", "back", "scroll", "scroll_up", "wait"):
        if kind in ("scroll", "scroll_up"):
            wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
            for value in ('PRESS', 'RELEASE'):
                window().event_simulate(type=wheel, value=value, x=at(rect)[0], y=at(rect)[1])
        elif rect is not None:
            press(*at(rect))
        return False
    capture("detail-0-plus-menu.png")
    checks["the_plus_menu_row_opens_the_card"] = kind == "click"
    press(*at(rect))
    return True


def _undo():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    x, y = area.x + area.width // 2, area.y + area.height // 2
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='Z', value=value, ctrl=True, x=x, y=y)


def tick():
    from angelo_agent import detail_kit, director, detail_system
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 300 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            state["geometry"] = geometry(build_scene())
            state["before"] = str(capture("detail-0-scene.png"))
            rect = next((r for r, a, v in view().get("hits", []) if a == "attach"), None)
            if rect is not None:
                press(*at(rect))
            state["phase"] = "plus"
            return .6
        if phase == "plus":
            state["phase"] = "card" if _plus(phase) else "plus"
            return .5
        if phase == "card":
            if not wait(phase, card_ready):
                return .2
            checks["the_card_opens_on_the_hulls_panels"] = card().page == "panels" and card().mesh == "Hull"
            press(*card_hit("faces", "FACING"))
            state["phase"] = "greebles"
            return .4
        if phase == "greebles":
            if not wait(phase, lambda: card().state["faces"] == "FACING" and hit_ready("greebles", "many")):
                return .2
            press(*card_hit("greebles", "many"))
            state["phase"] = "add_panels"
            return .4
        if phase == "add_panels":
            if not wait(phase, lambda: card().state["greebles"] == "many" and hit_ready("apply", "panels")):
                return .2
            checks["clicks_choose_top_faces_and_many_greebles"] = card().state["faces"] == "FACING" and \
                card().state["greebles"] == "many"
            capture("detail-1-panels-card.png")
            press(*card_hit("apply", "panels"))
            state["phase"] = "panels_done"
            return .6
        if phase == "panels_done":
            if not wait(phase, lambda: card().result is not None or card().error):
                return .2
            hull = bpy.data.objects["Hull"]
            got = receipt(hull, detail_system.PANELS_MODIFIER) if detail_system.PANELS_MODIFIER in hull.modifiers \
                else {}
            state["measured"]["panels"] = got
            checks["add_panels_puts_one_modifier_on_the_hull"] = not card().error and len(hull.modifiers) == 1 and \
                got.get("panels", 0) > 0 and got.get("greebles", 0) > 0 and got.get("chosen_faces") == 1
            checks["the_hulls_geometry_is_unchanged"] = geometry(hull) == state["geometry"]
            shot = capture("detail-2-panels.png")
            state["measured"]["panels_view_changed"] = round(changed(Path(state["before"]), shot), 4)
            checks["the_view_shows_the_panels"] = state["measured"]["panels_view_changed"] > 0.002
            press(*card_hit("close"))
            state["phase"] = "undo"
            return .5
        if phase == "undo":
            _undo()
            state["phase"] = "undone"
            return 1.0
        if phase == "undone":
            hull = bpy.data.objects["Hull"]
            checks["one_undo_removes_the_panels"] = not hull.modifiers and geometry(hull) == state["geometry"]
            capture("detail-3-undone.png")
            bpy.ops.object.select_all(action='DESELECT')
            for name in ("Pole L", "Pole R"):
                bpy.data.objects[name].select_set(True)   # The person picks the poles in the view.
            bpy.context.view_layer.objects.active = bpy.data.objects["Pole R"]
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.detail_card()
            state["phase"] = "cables"
            return .5
        if phase == "cables":
            if not wait(phase, card_ready):
                return .2
            checks["two_poles_open_the_cables_page"] = card().page == "cables" and \
                sorted(card().anchors) == ["Pole L", "Pole R"]
            press(*card_hit("count", 3))
            state["phase"] = "add_cables"
            return .4
        if phase == "add_cables":
            if not wait(phase, lambda: card().state["count"] == 3 and hit_ready("apply", "cables")):
                return .2
            capture("detail-4-cables-card.png")
            state["objects"] = {obj.name for obj in bpy.data.objects}
            press(*card_hit("apply", "cables"))
            state["phase"] = "cables_done"
            return .6
        if phase == "cables_done":
            if not wait(phase, lambda: card().result is not None or card().error):
                return .2
            made = [bpy.data.objects[n] for n in {o.name for o in bpy.data.objects} - state["objects"]]
            got = receipt(made[0], detail_system.CABLES_MODIFIER) if len(made) == 1 else {}
            state["measured"]["cables"] = {k: got.get(k) for k in ("runs", "lengths", "drops", "build_ms")}
            checks["add_cables_makes_one_object_with_three_runs"] = not card().error and len(made) == 1 and \
                got.get("runs") == 3 and got.get("anchors") and sorted(got["anchors"]) == ["Pole L", "Pole R"]
            capture("detail-5-cables.png")
            press(*card_hit("close"))
            state["phase"] = "kit"
            return .5
        if phase == "kit":
            with bpy.context.temp_override(window=window()):
                bpy.ops.angelo.detail_card()
            state["phase"] = "kit_page"
            return .5
        if phase == "kit_page":
            if not wait(phase, card_ready):
                return .2
            press(*card_hit("page", "kit"))
            state["phase"] = "kit_add"
            return .4
        if phase == "kit_add":
            if not wait(phase, lambda: card().page == "kit" and hit_ready("apply", "kit")):
                return .2
            press(*card_hit("apply", "kit"))
            state["phase"] = "kit_done"
            return .6
        if phase == "kit_done":
            if not wait(phase, lambda: card().result is not None):
                return .2
            groups = detail_kit.kit_groups()
            checks["the_kit_adds_six_asset_groups"] = len(groups) == len(detail_kit.KIT) and \
                all(g.asset_data is not None for g in groups.values())
            capture("detail-6-kit.png")
            press(*card_hit("close"))
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
