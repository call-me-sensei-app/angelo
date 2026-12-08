# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Sky and Sun / Lights card GUI suite's state and helpers (test_blender_sky_light_card, split by the 500-line
rule): the window, the views, captures, presses, the card's hits and the waits. Imported by the suite only."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402
import qa_hit  # noqa: E402
import qa_plus_menu  # noqa: E402
import qa_waits  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-sky-light-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "sky-light-card.json"
LANGUAGE = os.environ.get("ANGELO_SKY_LIGHT_QA_LANGUAGE", "")   # The Arabic variant's "ar_EG"; English otherwise.
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}, "language": LANGUAGE}
checks = state["checks"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def largest_view():
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def view_region():
    return next(r for r in largest_view().regions if r.type == 'WINDOW')


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def view3d_pixels(path):
    area = largest_view()
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = image.pixels[:]
    finally:
        bpy.data.images.remove(image)
    sx, sy = width / window().width, height / window().height
    x0, y0 = int(area.x * sx), int(area.y * sy)
    x1, y1 = int((area.x + area.width) * sx), int((area.y + area.height) * sy)
    return [tuple(round(pixels[(y * width + x) * 4 + c], 2) for c in range(3))
            for y in range(y0, y1, 4) for x in range(x0, x1, 4)]


def press(x, y):
    import qa_input
    qa_input.press(window(), x, y)


def event(kind, x, y, value='PRESS', **modifiers):
    window().event_simulate(type=kind, value=value, x=int(x), y=int(y), **modifiers)


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def at(rect, region=None):
    from qa_input import chat_point
    return chat_point(region or chat()[1], rect)


def card():
    from angelo_agent import card_host
    return card_host.active_card()


def card_hit(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for rect, name, found in reversed(active.plan.hits):
        if name == action and (value is None or found == value):
            return qa_hit.point(qa_hit.CARD, region, rect)   # Mirrored about the card itself right to left.
    raise AssertionError("No %s %s on the card" % (action, value))


def whole_on_card(*wanted):
    """Whether one of ``wanted`` ((action, value) pairs, value None for any) is whole on the card now, no scroll
    turned: inside a scroll window and not cut by it, clear of every window (pinned: the title bar, the header
    buttons, the action row the kit keeps as a footer), or an option of an open list (drawn over the card and its
    window, kept in the view by the kit: card_kit_fit.place_overlays)."""
    from angelo_agent import card_host, card_kit_fit
    plan = card_host._active.plan
    windows = [section["rect"] for section in plan.scroll.values()]
    sections = list(plan.scroll.values())
    from angelo_agent.ui_kit_rows import row_height
    # An open list's panel as drawn (its cover, inside the band the kit gives it), its options' action and the view's
    # height: an option counts only inside the view.
    panels = [(card_kit_fit.overlay_cover("select_popover", op[2], op[3], op[5]), op[3]["action"],
               op[3].get("region_h")) for op in plan.ops if op[0] == "kit" and op[1] == "select_popover"]
    rows = (row_height(plan.scale, True), row_height(plan.scale, False))

    def whole(rect, name):
        """Hits are cut to the window, so one touching its bottom edge is whole only at the section's end (and its top
        edge only at the start): elsewhere content runs on past that edge."""
        for p, action, height in panels:
            if name == action:   # An open list's option: reachable only whole inside the view.
                return (p[0] - 0.5 <= rect[0] and rect[0] + rect[2] <= p[0] + p[2] + 0.5 and p[1] - 0.5 <= rect[1]
                        and rect[1] + rect[3] <= p[1] + p[3] + 0.5 and rect[1] >= -0.5
                        and (height is None or rect[1] + rect[3] <= height + 0.5))
            cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
            if p[0] <= cx <= p[0] + p[2] and p[1] <= cy <= p[1] + p[3]:
                return False   # Under an open list: its press would land on the list.
        for section in sections:
            w = section["rect"]
            if not (w[0] - 0.5 <= rect[0] and rect[0] + rect[2] <= w[0] + w[2] + 0.5 and w[1] - 0.5 <= rect[1]
                    and rect[1] + rect[3] <= w[1] + w[3] + 0.5):
                continue
            # A list row of a list row's full height is whole even at an edge: a list's window shows whole rows
            # (card_kit_section.whole_steps), so its rows fill it edge to edge; a cut row is shorter.
            if any(abs(rect[3] - row) < 0.5 for row in rows):
                return True
            more_below = section["offset"] < section["content"] - section["visible"] - 0.5
            cut_below = rect[1] <= w[1] + 0.5 and more_below   # y up: a rect's bottom is rect[1].
            cut_above = rect[1] + rect[3] >= w[1] + w[3] - 0.5 and section["offset"] > 0.5
            return not (cut_below or cut_above)
        return all(rect[1] >= w[1] + w[3] - 0.5 or rect[1] + rect[3] <= w[1] + 0.5 for w in windows)
    return any(any(name == action and (value is None or found == value) for action, value in wanted)
               and whole(rect, name) for rect, name, found in plan.hits)


def reveal(*wanted):
    """True once one of ``wanted`` is whole on the card (``whole_on_card``). Otherwise turns the wheel over the card
    once, as a person would, and returns False (call again next tick): the card never shrinks (FR-12), so in a short
    view a control can lie past its scroll window. Down first; up from the end."""
    from angelo_agent import card_host
    if whole_on_card(*wanted):
        state.pop("reveal_unlaid", None)
        return True
    plan = card_host._active.plan
    windows = [section["rect"] for section in plan.scroll.values()]
    if not windows:   # Not laid out after the press that shows it yet (an opening list), or truly absent.
        since = state.setdefault("reveal_unlaid", time.monotonic())
        if time.monotonic() - since < 5.0 * qa_waits.timeout_scale():
            return False
        raise AssertionError("No %s on the card and nothing to scroll" % (wanted,))
    state.pop("reveal_unlaid", None)
    # An open list taller than the view scrolls in its own box (card_kit_fit.list_key: "list:<action>..."); an option
    # of it is reached by turning that list, anything else by the card's own scroll window.
    lists = [box for key, box in plan.scroll.items() for action, _value in wanted
             if key == f"list:{action}" or key.startswith((f"list:{action}@", f"list:{action}:", f"list:{action}="))]
    card_windows = [box for key, box in plan.scroll.items() if not key.startswith("list:")]
    section = (lists or card_windows or list(plan.scroll.values()))[0]
    end = section["content"] - section["visible"]
    turn = state.setdefault("reveal_turn", "down")
    if turn == "down" and section["offset"] >= end - 0.5:
        turn = "up"
    elif turn == "up" and section["offset"] <= 0.5:
        turn = "down"
    state["reveal_turn"] = turn
    state["measured"]["reveal_turns"] = state["measured"].get("reveal_turns", 0) + 1   # The whole run's, reported.
    # Counted per target: a short view's earlier reveals (a narrow, right-to-left run) never use up a later one's turns.
    target = repr(wanted)
    if state.get("reveal_for") != target:
        state["reveal_for"], state["reveal_tries"] = target, 0
    state["reveal_tries"] += 1
    if state["reveal_tries"] >= 200:
        state["measured"]["reveal_missed"] = {"wanted": target, "scroll": {key: {k: box[k] for k in (
            "rect", "content", "visible", "offset")} for key, box in plan.scroll.items()}}
        raise AssertionError("never reached %s" % (wanted,))
    area = next(a for a in window().screen.areas if a.session_uid == card_host._active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    x, y = qa_hit.point(qa_hit.CARD, region, section["rect"])
    wheel = 'WHEELDOWNMOUSE' if turn == "down" else 'WHEELUPMOUSE'
    for value in ('PRESS', 'RELEASE'):
        event(wheel, x, y, value=value)
    return False


def choose(action, value):
    """Press ``value`` of a Clouds or Haze choice: its segment, or (shown as a list) its list first. True once
    pressed; False while the list is opening (call again next tick). The list is opened once and its option pressed
    only once the card has it open and laid out: a second press on a list still opening would close it, and the click
    meant for an option would land on the control under it."""
    if card().open_choice != action:
        if not reveal((action, value), ("choice_open", action)):
            return False
        try:
            press(*card_hit(action, value))   # Segments.
            return True
        except AssertionError:
            if state.get("opening") != action:
                press(*card_hit("choice_open", action))
                state["opening"] = action
            return False
    try:
        press(*card_hit(action, value))
    except AssertionError:
        return False   # Open, not laid out yet.
    state.pop("opening", None)
    return True


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def hidden_share(target):
    """(share of ``target`` the open card hides, share it would hide on the view's other side) at 1x
    (card_keep_clear.covered; the card rect mirrored first in a right-to-left language, as it is drawn)."""
    from angelo_agent import card_host, card_keep_clear as keep
    from angelo_agent.ui_text import is_rtl
    plan, width = card_host._active.plan, view_region().width
    drawn = keep.canvas(plan.card, width, is_rtl())
    other = (width - drawn[0] - drawn[2],) + tuple(drawn[1:])
    return round(keep.covered(drawn, target), 3), round(keep.covered(other, target), 3)


def keeps_clear(name, target):
    """CK-1: the card hides at most COVER_LIMIT of what it acts on; where the view is too small for any corner to
    (1024 x 700: a 665 px view), at least no more than on the view's other side."""
    from angelo_agent import card_keep_clear as keep
    share, other = hidden_share(target)
    state["measured"][name] = {"hidden": share, "other_side": other, "view_width": view_region().width}
    checks[name] = share <= keep.COVER_LIMIT or share <= other + 1e-3


def qa_hit_names(action):
    from angelo_agent import card_host
    return [found for _rect, name, found in card_host._active.plan.hits if name == action]


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent",
                                                                            "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_SKY_LIGHT_CARD", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def build_scene():
    """A floor, a statue-like column and a camera on them; the largest 3D view through the camera in Material
    Preview with the scene's world and lights (what the sky changes)."""
    scene = bpy.context.scene
    for obj in list(scene.objects):
        if obj.type in {'MESH', 'CAMERA', 'LIGHT'}:
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_plane_add(size=40)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=3.0, location=(0.0, 0.0, 1.5))
    camera = bpy.data.objects.new("Shot Camera", bpy.data.cameras.new("Shot Camera"))
    scene.collection.objects.link(camera)
    camera.location, camera.rotation_euler = (0.0, -10.0, 2.5), (1.45, 0.0, 0.0)
    scene.camera = camera
    space = largest_view().spaces.active
    space.region_3d.view_perspective = 'CAMERA'
    space.shading.type = 'MATERIAL'
    space.shading.use_scene_world, space.shading.use_scene_lights = True, True


def open_plus_row(feature):
    """One step towards the + menu row ``feature``: True once it was clicked."""
    v = view()
    if not qa_plus_menu.is_open(v):
        # One press, then again only if the menu has not opened 1.5 s later: on a loaded machine the menu opens a few
        # ticks after the press, and a press while it opens closes it again.
        import qa_input
        rect = next((r for r, a, _v in v.get("hits", []) if a == "attach"), None)
        # A failure's report says what each closed-menu tick saw: no + button drawn, the last click still queued, or
        # sent (qa_input.sent) without opening the menu; read before a retry schedules the next click.
        mark = state.get("plus_sent_before")
        seen = [feature, "closed", "no_button" if rect is None else "waiting" if mark is None
                else "queued" if len(qa_input.sent) <= mark else "sent"]
        if rect is not None and time.monotonic() - state.get("plus_pressed", 0.0) > 1.5:
            state["plus_sent_before"] = len(qa_input.sent)   # The click is scheduled; qa_input records when it goes out.
            press(*at(rect))
            state["plus_pressed"] = time.monotonic()
        steps = state.setdefault("plus_steps", [])
        if not steps or steps[-1] != seen:
            steps.append(seen)
        return False
    state.pop("plus_pressed", None)
    state.pop("plus_sent_before", None)
    kind, rect = qa_plus_menu.step(v, "popup_add_open", feature)
    state.setdefault("plus_steps", []).append([feature, kind])
    if kind == "click":
        press(*at(rect))
        return True
    if kind in ("scroll", "scroll_up"):
        wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
        for value in ('PRESS', 'RELEASE'):
            event(wheel, *at(rect), value=value)
    elif kind in ("open", "back") and rect is not None:
        press(*at(rect))
    return False


def floor_pixel(point):
    """Window pixels of a world point in the largest 3D View (qa_hit's RAW space: a viewport never mirrors)."""
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    region = view_region()
    local = location_3d_to_region_2d(region, largest_view().spaces.active.region_3d, point)
    return qa_hit.xy(qa_hit.RAW, region, local.x, local.y)
