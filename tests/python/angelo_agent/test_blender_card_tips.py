# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tooltips on icon-only card controls in the real window (``card_tips``; doc/angelo/ui_kit.rst, "Tooltips").

The ui_kit gallery card (``ui_kit_gallery_card``) in the real ``card_host``, driven by real events
(``Window.event_simulate``): resting the pointer on the card's close x shows "Close" after the rest delay and not
before; a secret field's eye says "Show what you typed"; reaching the close x with Tab shows its tip at once; and the
tip stays inside the 3D view at a small interface scale, in Arabic (right to left, where the build translates) and in
Blender's light theme. Nothing leaves the computer. Run through ``run_native_suites.py --gui --include
test_blender_card_tips``; check ``card-tips.json`` and look at the screenshots it lists.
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_crash_gui as gui  # noqa: E402  (window, pointer and screenshot helpers)
import ui_kit_gallery_card as gallery  # noqa: E402
import qa_hit  # noqa: E402  (map card pixels into the screenshot)
from update_crash_gui import until, window  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-card-tips-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "card-tips.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "early", "success": False, "checks": {}, "measured": {}}
started = time.monotonic()


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
        state["failed_checks"] = [name for name, value in state["checks"].items() if not value]
    state.pop("scenario", None)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CARD_TIPS", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 240, "The fixture timed out in " + state["phase"]
        if state["phase"] == "early":
            state["phase"] = "run"
            state["scenario"] = scenario(state["checks"])
            return .5
        try:
            next(state["scenario"])
        except StopIteration:
            finish()
            return None
        return .1
    except Exception as error:
        finish(error)
        return None


def ui():
    return gui.host()._active.ui


def plan():
    return gui.host()._active.plan


def rest(seconds):
    until_time = time.monotonic() + seconds
    while time.monotonic() < until_time:
        yield


def inside_view(rect):
    region = gui.card_region()[1]
    return rect is not None and rect[0] >= 0 and rect[1] >= 0 and rect[0] + rect[2] <= region.width and \
        rect[1] + rect[3] <= region.height


def show_page(card, page):
    card.page = page
    card.ver += 1
    gui.host()._redraw()


def hover_tip(checks, name, action, value, expected, shot):
    """Rest on ``(action, value)``: no tip before the delay, the expected one after it, inside the view."""
    from angelo_agent import canvas_controls, card_tips
    canvas_controls.last_tip = None
    gui.move_to(*gui.center(gui.hit_rect(action, value)))
    yield
    yield
    early = card_tips.due(plan(), ui())
    yield from rest(canvas_controls.TIP_DELAY + 0.3)
    gui.host()._redraw()
    yield
    late = card_tips.due(plan(), ui())
    checks[name + "_waits_for_the_rest"] = early is None
    checks[name + "_then_shows"] = late is not None and late[1] == expected
    checks[name + "_is_drawn_inside_the_view"] = inside_view(canvas_controls.last_tip)
    state["measured"][name] = canvas_controls.last_tip
    gui.capture(shot)


def narrow_providers_pencil(checks, source, region):
    import numpy as np
    import qa_hit
    import qa_look
    import view_scroll
    from _bpy import _angelo_jobs
    from angelo_agent import card_tips, canvas_controls, preferences_ui, providers_page_host as page, window_tips
    from angelo_agent import ui as agent_ui

    owner = window()
    if "angelo_agent" not in bpy.context.preferences.addons:
        # The suite runs without the add-on's interface (no default chat). AI Providers draws its page only for the
        # enabled add-on (USERPREF_PT_ai_providers shows its Enable button otherwise): enable it, as that button does.
        # The suite ends after this step. The gallery steps registered the card host themselves (scenario): it goes
        # first, so the add-on registers its own.
        from angelo_agent import card_host
        if hasattr(bpy.types, "ANGELO_OT_card_host"):
            card_host.unregister()
        assert bpy.ops.preferences.addon_enable(module="angelo_agent") == {'FINISHED'}
        # Enabling Angelo schedules its first tab build: act only once its start-up is over.
        import qa_boot
        yield from until("angelo_started", lambda: qa_boot.started(owner))
    store = agent_ui.connections()
    connection = store.add("ANTHROPIC", "API_KEY", name="Tooltip fixture")
    target = ("edit", connection["id"])
    look = qa_look.apply(language="en_US", scale=1.0)
    prefs = bpy.context.preferences
    previous_tooltips, prefs.view.show_tooltips = prefs.view.show_tooltips, True
    old_areas = {area.as_pointer() for area in owner.screen.areas}
    panel = None
    try:
        # Use a real Preferences editor in a narrow split, with its navigation hidden.
        scale = prefs.system.ui_scale
        with bpy.context.temp_override(window=owner, area=source, region=region):
            assert bpy.ops.screen.area_split(direction='VERTICAL', factor=1 - 111 * scale / source.width) == {'FINISHED'}
        yield from until("the narrow Preferences split", lambda: len(owner.screen.areas) > len(old_areas))
        panel = min((area for area in owner.screen.areas if area.type == 'VIEW_3D'), key=lambda area: area.width)
        panel.type = 'PREFERENCES'
        preferences_ui.select()
        part = next(r for r in panel.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(window=owner, area=panel, region=part):
            # SpacePreferences uses RGN_TYPE_UI ('UI') for its left navigation sidebar (space_userpref.cc).
            assert bpy.ops.screen.region_toggle(region_type='UI') == {'FINISHED'}
        _angelo_jobs.window_activate_simulate(owner)
        yield from until("the narrow Providers plan", lambda: page.plan_for(part) and
                         owner.session_uid in page._modals and target in page.plan_for(part).tips)
        page_plan = lambda: page.plan_for(part)
        # Missing-key Anthropic emits both Replace key and the pencil with the same action; tip_places picks only the pencil.
        assert target in page_plan().tip_places, "Providers plan must record the pencil's tip place"
        action_hits = lambda: [box for box, action, value in page_plan().hits if (action, value) == target]
        placed_hits = lambda: [box for box in action_hits() if card_tips._at(box, page_plan(), target)]
        assert len(action_hits()) >= 2 and len(placed_hits()) == 1, (action_hits(), placed_hits())
        pencil = lambda: placed_hits()[0]
        worded = lambda: next(box for box in action_hits() if not card_tips._at(box, page_plan(), target))
        assert canvas_controls.tip_wrap_width(scale, part.width) < 80 * scale
        for _ in range(6):
            boxes = (worded(), pencil())
            if all(0 <= b[1] and b[1] + b[3] <= part.height for b in boxes):
                break
            mid = (min(b[1] for b in boxes) + max(b[1] + b[3] for b in boxes)) / 2
            pan = view_scroll.down if mid < part.height / 2 else view_scroll.up
            pan(owner, panel, part, abs(mid - part.height / 2))
            yield
        wx, wy, ww, wh = worded()
        x, y, w, h = pencil()
        assert 0 <= wy < wy + wh <= part.height and 0 <= wx < part.width
        assert 0 <= y < y + h <= part.height and 0 <= x < part.width
        wpoint = qa_hit.ipoint(qa_hit.PIXELS, part, (wx, wy, min(ww, part.width - wx), wh), rtl=False)
        px, py = qa_hit.ipoint(qa_hit.PIXELS, part, (x, y, min(w, part.width - x), h), rtl=False)

        # Hover Replace key first: shares ("edit", id), must show neither native nor canvas tooltip.
        window_tips.last, canvas_controls.last_tip = None, None
        owner.event_simulate(type='MOUSEMOVE', value='NOTHING', x=wpoint[0], y=wpoint[1])
        yield from rest(canvas_controls.TIP_DELAY + 0.3)
        panel.tag_redraw()
        yield
        checks["narrow_providers_worded_button_shows_no_tooltip"] = (
            window_tips.last is None and not any(owner.tooltip_rect()) and canvas_controls.last_tip is None)

        # Move directly from Replace key onto the pencil in one motion event: restarts hover and opens the native tip.
        owner.event_simulate(type='MOUSEMOVE', value='NOTHING', x=px, y=py)
        yield from until("the Providers pencil's native hover tooltip",
                         lambda: window_tips.last and any(owner.tooltip_rect()))
        tip = card_tips.text(page_plan().tips[target])
        checks["narrow_providers_pencil_hover_names_the_connection_action"] = window_tips.last[0] == tip
        before = gui.capture("card-tip-07-providers-hover.png", owner)

        # Move directly back to Replace key: withdraws the native tip cleanly, then return to pencil for focus check.
        owner.event_simulate(type='MOUSEMOVE', value='NOTHING', x=wpoint[0], y=wpoint[1])
        yield from until("moving from pencil to Replace key clears the native tip",
                         lambda: not any(owner.tooltip_rect()))
        owner.event_simulate(type='MOUSEMOVE', value='NOTHING', x=px, y=py)
        yield from until("returning to the Providers pencil reopens its native tip",
                         lambda: any(owner.tooltip_rect()))

        page_ui = page._ui[part.session_uid]
        for _ in range(len(page_plan().focus_order) + 1):
            if page_ui.focus == target:
                break
            for value in ('PRESS', 'RELEASE'):
                owner.event_simulate(type='TAB', value=value, x=px, y=py)
            yield
        canvas_controls.last_tip = None
        panel.tag_redraw()
        yield from until("the focused Providers pencil's canvas tooltip",
                         lambda: page_ui.focus == page_ui.hover == target and canvas_controls.last_tip is not None)
        after = gui.capture("card-tip-08-providers-focus.png", owner)
        box = canvas_controls.last_tip
        x, y, w, h = map(round, qa_hit.rect(qa_hit.PIXELS, part, box, rtl=False))
        pad = max(2, round(5 * scale))
        interior = (slice(y + pad, y + h - pad), slice(x + pad, x + w - pad), slice(None, 3))
        old, new = gui.pixels(before)[interior], gui.pixels(after)[interior]
        assert new.size, "The focused tooltip needs a visible interior"
        fill = np.median(new.reshape(-1, 3), axis=0)
        ink = (np.abs(new - fill) > 20).any(axis=2)
        due = card_tips.due(page_plan(), page_ui)
        checks["narrow_providers_focus_paints_the_label_with_pointer_still_on_the_pencil"] = (
            not any(owner.tooltip_rect()) and due is not None and card_tips.text(due[1]) == tip
            and bool(np.any(ink & (new != old).any(axis=2))))
    finally:
        if panel is not None:
            panel.type = 'VIEW_3D'
        prefs.view.show_tooltips = previous_tooltips
        qa_look.restore(look)
        store.remove(connection["id"])


def scenario(checks):
    from angelo_agent import card_host, card_tips, canvas_controls
    yield from until("a 3D view", lambda: any(a.type == 'VIEW_3D' for a in window().screen.areas))
    for _ in range(2):   # Close the startup splash (Escape, then the pointer away from it).
        window().event_simulate(type='ESC', value='PRESS', x=40, y=40)
        window().event_simulate(type='ESC', value='RELEASE', x=40, y=40)
        window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=20, y=20)
        yield
    if not hasattr(bpy.types, "ANGELO_OT_card_host"):
        card_host.register()
    from angelo_agent import chat_view
    if chat_view._shader is None:
        import gpu
        chat_view.reload_fonts()
        chat_view._shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    card = gallery.Gallery()
    card_host.request(card)
    yield from until("the gallery card", lambda: card_host.pump(lambda: True) or gui.active(card.kind))
    yield from until("its first layout", lambda: gui.active(card.kind))
    show_page(card, 0)
    yield
    checks["the_close_x_has_a_tip"] = plan().tips.get(("close", None)) == card_tips.CLOSE
    yield from hover_tip(checks, "close", "close", None, card_tips.CLOSE, "card-tip-01-close.png")
    if gallery.HAS_FIELDS:
        show_page(card, 2)
        gui.park_pointer()
        yield
        yield from hover_tip(checks, "eye", "reveal", "key", card_tips.SHOW, "card-tip-02-eye.png")
    show_page(card, 0)
    gui.park_pointer()
    yield
    canvas_controls.last_tip = None
    for _ in range(40):   # Tab to the close x: its tip shows at once.
        if ui().focus == ("close", None):
            break
        gui.key('TAB')
        yield
    gui.host()._redraw()
    yield
    checks["keyboard_focus_shows_it_at_once"] = ui().focus == ("close", None) and \
        card_tips.due(plan(), ui()) is not None
    path = gui.capture("card-tip-03-keyboard.png")
    part = gui.card_region()[1]
    tip = canvas_controls.last_tip
    explanation = card_tips.due(plan(), ui())
    checks["keyboard_label_has_visible_ink_with_the_pointer_away"] = False
    if inside_view(tip) and ui().hover != ui().focus and explanation and explanation[1] == card_tips.CLOSE:
        x, y, w, h = map(round, tip)
        pad = max(2, round(5 * plan().scale))   # Exclude the outline from the glyph probe.
        px, py, pw, ph = map(round, qa_hit.rect(qa_hit.PIXELS, part, (x + pad, y + pad, w - 2 * pad, h - 2 * pad),
                                                rtl=False))
        pixels = gui.pixels(path)[py:py + ph, px:px + pw, :3]
        checks["keyboard_label_has_visible_ink_with_the_pointer_away"] = bool((pixels.min(axis=2) > 127).any())
    prefs = bpy.context.preferences.view
    previous, prefs.ui_scale = prefs.ui_scale, 0.8
    show_page(card, 0)
    gui.park_pointer()
    yield
    yield
    ui().focus = None
    yield from hover_tip(checks, "small", "close", None, card_tips.CLOSE, "card-tip-04-small.png")
    prefs.ui_scale = previous
    if bpy.app.build_options.international:
        prefs.use_translate_interface, prefs.language = True, 'ar_EG'
        show_page(card, 0)
        gui.park_pointer()
        yield
        yield
        yield from hover_tip(checks, "arabic", "close", None, card_tips.CLOSE, "card-tip-05-arabic.png")
        prefs.language = 'en_US'
    else:
        state["measured"]["arabic"] = "WITH_INTERNATIONAL is off in this build"
    presets = [p for folder in bpy.utils.preset_paths("interface_theme") for p in Path(folder).glob("*.xml")
               if "light" in p.stem.lower()]
    if presets:   # Last: the light theme stays on for the rest of this run.
        bpy.ops.script.execute_preset(filepath=str(presets[0]), menu_idname="USERPREF_MT_interface_theme_presets")
        show_page(card, 0)
        gui.park_pointer()
        yield
        yield
        yield from hover_tip(checks, "light", "close", None, card_tips.CLOSE, "card-tip-06-light.png")
    source, region, _ = gui.card_region()
    card_host.close("done")
    yield
    yield from narrow_providers_pencil(checks, source, region)


if __name__ == "__main__":
    bpy.app.timers.register(tick, first_interval=1.0)
