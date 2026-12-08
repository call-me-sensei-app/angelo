# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit's frame following native edits in the running app (doc/angelo/detail_kit.rst, "Native evidence").

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. A flat deck (a plane at scale (1, 1, 2)) gets panels from the card's Add; Apply Scale (the native
operator, one undo step) keeps the panels' world height; a real Ctrl+Z and Ctrl+Shift+Z keep it too. A donor's
panels are copied with Copy Modifiers onto a crate at unit scale, the crate is scaled 3x and the stack copied again:
the crate takes its own axes, and Ctrl+Z / Ctrl+Shift+Z restore the first and the second copy's frames. An Apply
Scale made while a person's G move is in progress, and a scale of the deck after it, wait for the move
(``edit_tool_hold``) and are followed together once it is cancelled: the applied height, doubled. An Apply made
during a view turn (a held modal that ends with no scene update) is delivered by the held-update retry timer alone.
Then 2,000 unrelated objects are moved with a real G drag and click while the holders stand: the frame handler's
time per update is measured on the modal drag and, apart, from its confirming click until nothing held is left, with
the native update query and again with the Python walk, and the native drag hands Python no update at all.

Run through ``run_native_suites.py --gui --include test_blender_detail_evidence_gui``; check
``detail-evidence-gui.json`` for ``success`` and ``phase == "complete"``. Its screenshots are the GUI proof.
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

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402  (window pixels of a surface's points)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)
from detail_evidence_gui_support import summary, timed_handler, untimed  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-evidence-gui"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "detail-evidence-gui.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()
RUBBLE = 2000
DRAG_MOVES = 24


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def middle():
    area = view3d()
    return area.x + area.width // 2, area.y + area.height // 2


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def key(kind, **modifiers):
    x, y = middle()
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y, **modifiers)


def to_the_view():
    """Escape with the pointer over the view: the chat's composer has the keyboard from start-up and would take Ctrl+Z
    or G as text; Escape leaves it without touching the scene (a click on the view would select)."""
    x, y = middle()
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    key('ESC')


def card_closed():
    from angelo_agent import card_host
    return not card_host.is_active("detail_kit")


def card():
    from angelo_agent import card_host
    return card_host.active_card()


def card_ready():
    from angelo_agent import card_host
    return card_host.is_active("detail_kit") and card_host._active.plan is not None


def card_hit(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for rect, name, found in reversed(active.plan.hits):
        if name == action and (value is None or found == value):
            return qa_hit.point(qa_hit.PIXELS, region, rect)
    raise AssertionError("No %s %s on the card" % (action, value))


def press(x, y):
    import qa_input
    qa_input.press(window(), x, y)


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def height(name):
    """World z extent of the object's evaluated mesh (the deck is flat: this is the panels' height)."""
    from angelo_agent import detail_system
    obj = bpy.data.objects[name]
    source = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = source.to_mesh()
    try:
        co = detail_system._world_points(mesh, obj.matrix_world)
        return float(co[:, 2].max() - co[:, 2].min()), len(mesh.polygons)
    finally:
        source.to_mesh_clear()


def axes(name):
    from angelo_agent import detail_frame
    return [detail_frame._axes(mod).round(4).tolist() for mod in detail_frame.frame_mods(bpy.data.objects[name])]


def world(name):
    return np.array(bpy.data.objects[name].matrix_world)[:3, :3].round(4).tolist()


def select(*names):
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    for name in names:
        bpy.data.objects[name].select_set(True)
    bpy.context.view_layer.objects.active = bpy.data.objects[names[0]]


def operator(call, **props):
    with bpy.context.temp_override(window=window(), area=view3d()):
        return call('EXEC_DEFAULT', True, **props)   # One undo step, as the menu entry makes.


def build_scene():
    for obj in list(bpy.context.scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0.0, 0.0, 0.0))
    deck = bpy.context.active_object
    deck.name, deck.scale = "Deck", (1.0, 1.0, 2.0)
    for name, x in (("Donor", -3.5), ("Crate", 3.5)):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x, 0.0, 0.5))
        bpy.context.active_object.name = name
    rubble = bpy.data.meshes.new("Rubble")
    rubble.from_pydata([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)], [], [(0, 1, 2)])
    for i in range(RUBBLE):
        obj = bpy.data.objects.new("Rubble", rubble)
        obj.location = (-10.0 - (i % 50) * 0.2, -10.0 - (i // 50) * 0.2, 0.0)
        bpy.context.scene.collection.objects.link(obj)
    select("Deck")
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo_push(message="Detail evidence QA scene")


def open_card():
    with bpy.context.temp_override(window=window()):
        bpy.ops.angelo.detail_card()


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state.pop("calls", None)
    state.pop("saved", None)
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DETAIL_EVIDENCE_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def drag_phase(arm, after):
    """One real G drag of the rubble: press G, then one pointer move per tick, then a left click; timed."""
    from angelo_agent import detail_evidence, detail_frame
    step = state.setdefault("drag_step", 0)
    if step == 0:
        detail_evidence.python_walk[0] = arm == "python"
        select(*[o.name for o in bpy.data.objects if o.name.startswith("Rubble")][:1])
        for obj in bpy.data.objects:
            if obj.name.startswith("Rubble"):
                obj.select_set(True)
        state["calls"] = []
        state["seen_before"] = detail_frame._state["seen_updates"]
        state["saved"] = timed_handler(state)
        state["start_location"] = tuple(bpy.data.objects["Rubble"].location)
        to_the_view()
        key('G')
    elif step <= DRAG_MOVES:
        x, y = middle()
        window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 6 * step, y=y + 3 * step)
    elif step == DRAG_MOVES + 1:
        x, y = middle()
        state["released"] = True
        for value in ('PRESS', 'RELEASE'):
            window().event_simulate(type='LEFTMOUSE', value=value, x=x + 6 * DRAG_MOVES, y=y + 3 * DRAG_MOVES)
    elif step >= DRAG_MOVES + 3:   # Timed until the release's update ran and nothing held is left to retry.
        from angelo_agent import detail_frame_life, edit_tool_hold
        if edit_tool_hold.running() or detail_frame._pending or \
                bpy.app.timers.is_registered(detail_frame_life._retry_pending):
            wait("drain_" + arm, lambda: False, limit=10)
            state["drag_step"] = step + 1
            return .05
        state.pop("released", None)
        untimed(state.pop("saved"))
        moved = tuple(bpy.data.objects["Rubble"].location) != state["start_location"]
        result = summary(state.pop("calls"))
        result["python_updates_seen"] = detail_frame._state["seen_updates"] - state.pop("seen_before")
        result["rubble_moved"] = moved
        state["measured"]["drag_" + arm] = result
        detail_evidence.python_walk[0] = False
        state["drag_step"] = 0
        state["phase"] = after
        return .5
    state["drag_step"] = step + 1
    return .05


ORIGIN_PHASES = ("origins_start", "origins_preview", "origins_cancelled", "origins_confirmed", "origins_undone")


def frame_state():
    """Raw state: unrounded sockets, both saved properties, base positions and corner order (winding)."""
    from angelo_agent import detail_frame
    deck = bpy.data.objects["Deck"]
    basis = deck.get(detail_frame.BASIS)
    return {"height": height("Deck"), "axes": [detail_frame._axes(mod).tolist() for mod in detail_frame.frame_mods(deck)],
            "record": deck.get(detail_frame.SEEN), "basis": basis.to_list() if hasattr(basis, "to_list") else basis,
            "positions": [tuple(v.co) for v in deck.data.vertices],
            "corners": [loop.vertex_index for loop in deck.data.loops], "scale": tuple(deck.scale)}


def origins_drag():
    """S pressed away from the deck's origin and the pointer moved further out: a scale of about 1.3, not through
    the pivot."""
    x, y = middle()
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 120, y=y + 60)
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='S', value=value, x=x + 120, y=y + 60)
    window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=x + 160, y=y + 80)


def origins_phase(phase):
    """Affect Only Origins in a real S drag on the paneled deck at scale (1, 1, 2): while the drag previews, after a
    right-click cancel (frames and record as at the start), after a confirmed drag and after Ctrl+Z."""
    from angelo_agent import edit_tool_hold
    tools = bpy.context.scene.tool_settings
    x, y = middle()
    measured = state["measured"]
    if phase == "origins_start":
        deck = bpy.data.objects["Deck"]
        deck.scale = (1.0, 1.0, 2.0)
        bpy.context.view_layer.update()
        select("Deck")
        with bpy.context.temp_override(window=window()):
            bpy.ops.ed.undo_push(message="Deck scaled for Affect Only Origins")   # The step Ctrl+Z returns to.
        measured["origins_start"] = frame_state()
        tools.use_transform_data_origin = True
        to_the_view()
        origins_drag()
        state["phase"] = "origins_preview"
        return .4
    start = measured["origins_start"]
    if phase == "origins_preview":
        preview = frame_state()
        measured["origins_preview"] = {"height": preview["height"], "scale": preview["scale"]}
        checks["origins_preview_keeps_the_relief"] = edit_tool_hold.running() and preview["scale"] != start["scale"] \
            and abs(preview["height"][0] - start["height"][0]) < 1e-5 * start["height"][0]
        capture("evidence-6b-origins-preview.png")
        for value in ('PRESS', 'RELEASE'):   # Right-click cancels the drag.
            window().event_simulate(type='RIGHTMOUSE', value=value, x=x + 160, y=y + 80)
        state["phase"] = "origins_cancelled"
        return .4
    if phase == "origins_cancelled":
        if not wait(phase, lambda: not edit_tool_hold.running()):
            return .2
        cancelled = frame_state()
        measured["origins_cancelled"] = cancelled
        checks["origins_cancel_gives_back_the_frames_and_record"] = cancelled["axes"] == start["axes"] and \
            cancelled["record"] == start["record"] and cancelled["basis"] == start["basis"] and \
            cancelled["positions"] == start["positions"] and cancelled["corners"] == start["corners"] and \
            cancelled["scale"] == start["scale"] and \
            abs(cancelled["height"][0] - start["height"][0]) < 1e-5 * start["height"][0]
        origins_drag()
        for value in ('PRESS', 'RELEASE'):   # A left click confirms it.
            window().event_simulate(type='LEFTMOUSE', value=value, x=x + 160, y=y + 80)
        state["phase"] = "origins_confirmed"
        return .4
    if phase == "origins_confirmed":
        from angelo_agent import detail_frame
        if not wait(phase, lambda: not edit_tool_hold.running() and not detail_frame._pending):
            return .2
        tools.use_transform_data_origin = False
        confirmed = frame_state()
        measured["origins_confirmed"] = confirmed
        from detail_evidence_support import acknowledged
        checks["origins_confirmed_keeps_the_relief_and_the_record"] = confirmed["scale"] != start["scale"] and \
            abs(confirmed["height"][0] - start["height"][0]) < 1e-5 * start["height"][0] and \
            acknowledged(bpy.data.objects["Deck"])
        capture("evidence-6c-origins-confirmed.png")
        key('Z', ctrl=True)
        state["phase"] = "origins_undone"
        return 1.0
    undone = frame_state()
    measured["origins_undone"] = undone
    checks["origins_undo_gives_back_the_frames"] = undone["axes"] == start["axes"] and \
        undone["scale"] == start["scale"] and abs(undone["height"][0] - start["height"][0]) < 1e-5 * start["height"][0]
    state["phase"] = "drag_native"
    return .5


def tick():
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            from angelo_agent import director
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            build_scene()
            capture("evidence-0-scene.png")
            open_card()
            state["phase"] = "deck_card"
            return .5
        if phase == "deck_card":
            if not wait(phase, card_ready):
                return .2
            checks["the_card_opens_on_the_decks_panels"] = card().page == "panels" and card().mesh == "Deck"
            press(*card_hit("apply", "panels"))
            state["phase"] = "deck_added"
            return .6
        if phase == "deck_added":
            if not wait(phase, lambda: card().result is not None or card().error):
                return .2
            checks["the_decks_panels_were_added"] = not card().error
            capture("evidence-1-deck-panels.png")   # Drawn: the card's hits are the result page's.
            press(*card_hit("close"))
            state["phase"] = "deck_closed"
            return .5
        if phase == "deck_closed":
            if not wait(phase, card_closed):
                return .2
            state["measured"]["deck_before"] = height("Deck")
            checks["panels_raise_the_flat_deck"] = state["measured"]["deck_before"][0] > 1e-4
            select("Deck")
            state["measured"]["apply"] = str(operator(bpy.ops.object.transform_apply, location=False,
                                                      rotation=False, scale=True))
            state["phase"] = "deck_applied"
            return .5
        if phase == "deck_applied":
            got, before = height("Deck"), state["measured"]["deck_before"]
            state["measured"]["deck_applied"] = got
            checks["apply_scale_keeps_the_panels_height"] = tuple(bpy.data.objects["Deck"].scale) == (1.0, 1.0, 1.0) \
                and got[1] == before[1] and abs(got[0] - before[0]) < 1e-5
            capture("evidence-2-deck-applied.png")
            to_the_view()
            key('Z', ctrl=True)
            state["phase"] = "deck_undone"
            return 1.0
        if phase == "deck_undone":
            got, before = height("Deck"), state["measured"]["deck_before"]
            state["measured"]["deck_undone"] = got
            checks["undo_keeps_the_panels_height"] = tuple(bpy.data.objects["Deck"].scale) == (1.0, 1.0, 2.0) \
                and abs(got[0] - before[0]) < 1e-5
            key('Z', ctrl=True, shift=True)
            state["phase"] = "deck_redone"
            return 1.0
        if phase == "deck_redone":
            got, before = height("Deck"), state["measured"]["deck_before"]
            state["measured"]["deck_redone"] = got
            checks["redo_keeps_the_panels_height"] = tuple(bpy.data.objects["Deck"].scale) == (1.0, 1.0, 1.0) \
                and abs(got[0] - before[0]) < 1e-5
            capture("evidence-3-deck-redone.png")
            select("Donor")
            open_card()
            state["phase"] = "donor_card"
            return .5
        if phase == "donor_card":
            if not wait(phase, lambda: card_ready() and card().mesh == "Donor"):
                return .2
            press(*card_hit("apply", "panels"))
            state["phase"] = "donor_added"
            return .6
        if phase == "donor_added":
            if not wait(phase, lambda: card().result is not None or card().error):
                return .2
            checks["the_donors_panels_were_added"] = not card().error
            capture("evidence-4-donor-panels.png")
            press(*card_hit("close"))
            state["phase"] = "donor_closed"
            return .5
        if phase == "donor_closed":
            if not wait(phase, card_closed):
                return .2
            select("Donor", "Crate")
            state["measured"]["copy_1"] = str(operator(bpy.ops.object.make_links_data, type="MODIFIERS"))
            state["phase"] = "copied_once"
            return .5
        if phase == "copied_once":
            state["measured"]["crate_axes_1"] = axes("Crate")
            checks["first_copy_takes_the_crates_axes"] = axes("Crate") == [world("Crate")]
            bpy.data.objects["Crate"].scale = (3.0, 3.0, 3.0)
            with bpy.context.temp_override(window=window()):
                bpy.ops.ed.undo_push(message="Scale the crate")
            select("Donor", "Crate")
            state["measured"]["copy_2"] = str(operator(bpy.ops.object.make_links_data, type="MODIFIERS"))
            state["phase"] = "copied_twice"
            return .5
        if phase == "copied_twice":
            state["measured"]["crate_axes_2"] = axes("Crate")
            checks["second_copy_takes_the_scaled_crates_axes"] = axes("Crate") == [world("Crate")] and \
                abs(world("Crate")[0][0] - 3.0) < 1e-4
            capture("evidence-5-crate-copied.png")
            to_the_view()
            key('Z', ctrl=True)
            state["phase"] = "copy_undone"
            return 1.0
        if phase == "copy_undone":
            state["measured"]["crate_axes_undone"] = axes("Crate")
            checks["undo_restores_the_first_copys_frame"] = axes("Crate") == [np.eye(3).tolist()]
            key('Z', ctrl=True, shift=True)
            state["phase"] = "copy_redone"
            return 1.0
        if phase == "copy_redone":
            state["measured"]["crate_axes_redone"] = axes("Crate")
            checks["redo_restores_the_second_copys_frame"] = axes("Crate") == [world("Crate")] and \
                abs(world("Crate")[0][0] - 3.0) < 1e-4
            deck = bpy.data.objects["Deck"]
            deck.scale = (1.0, 1.0, 3.0)
            with bpy.context.temp_override(window=window()):
                bpy.ops.ed.undo_push(message="Scale the deck")
            bpy.context.view_layer.update()
            state["measured"]["deck_scaled"] = height("Deck")
            select("Rubble")
            to_the_view()
            key('G')   # A person's move holds the frame check (edit_tool_hold) until it ends.
            state["phase"] = "held_apply"
            return .5
        if phase == "held_apply":
            from angelo_agent import detail_frame, detail_frame_life, edit_tool_hold
            checks["a_move_holds_the_frame_check"] = edit_tool_hold.running()
            deck = bpy.data.objects["Deck"]
            with bpy.context.temp_override(window=window(), area=view3d(), active_object=deck, object=deck,
                                           selected_objects=[deck], selected_editable_objects=[deck]):
                state["measured"]["held_apply"] = str(bpy.ops.object.transform_apply(
                    'EXEC_DEFAULT', True, location=False, rotation=False, scale=True))
            bpy.context.view_layer.update()
            state["measured"]["held_pending"] = len(detail_frame._pending)
            checks["the_held_apply_waits_for_the_move"] = deck.name_full in \
                {entry[0].name_full for entry in detail_frame._pending.values()}
            deck.scale = (1.0, 1.0, 2.0)   # Then scaled again before the move ends: checked together with the Apply.
            bpy.context.view_layer.update()
            x, y = middle()
            for value in ('PRESS', 'RELEASE'):   # Right-click cancels the move.
                window().event_simulate(type='RIGHTMOUSE', value=value, x=x, y=y)
            state["phase"] = "held_drained"
            return .3
        if phase == "held_drained":
            from angelo_agent import detail_frame, detail_frame_life, edit_tool_hold
            if not wait(phase, lambda: not edit_tool_hold.running() and not detail_frame._pending):
                return .2
            got, before = height("Deck"), state["measured"]["deck_scaled"]
            state["measured"]["deck_held_applied"] = got
            checks["the_held_apply_then_scale_doubles_the_applied_height_once_the_move_ends"] = \
                tuple(bpy.data.objects["Deck"].scale) == (1.0, 1.0, 2.0) and got[1] == before[1] and \
                abs(got[0] - 2.0 * before[0]) < 1e-5 * before[0]
            capture("evidence-6-held-apply.png")
            state["phase"] = "timer_hold"
            return .5
        if phase == "timer_hold":   # A view turn holds the check and ends with no scene update: only the retry.
            state["measured"]["deck_timer_before"] = height("Deck")
            state["calls"] = []
            state["saved"] = timed_handler(state)   # Records into the list just made.
            x, y = middle()
            import qa_input   # A view turn held mid-drag: pressed, moved past the threshold, not released yet.
            qa_input.send(window(), qa_input.drag_path((x, y), (x + 40, y + 10), button='MIDDLEMOUSE', release=False))
            state["phase"] = "timer_apply"
            return .3
        if phase == "timer_apply":
            from angelo_agent import detail_frame, detail_frame_life, edit_tool_hold
            checks["a_view_turn_holds_the_frame_check"] = edit_tool_hold.running()
            deck = bpy.data.objects["Deck"]
            with bpy.context.temp_override(window=window(), area=view3d(), active_object=deck, object=deck,
                                           selected_objects=[deck], selected_editable_objects=[deck]):
                bpy.ops.object.transform_apply('EXEC_DEFAULT', True, location=False, rotation=False, scale=True)
            bpy.context.view_layer.update()
            state["measured"]["timer_pending"] = len(detail_frame._pending)
            x, y = middle()
            window().event_simulate(type='MIDDLEMOUSE', value='RELEASE', x=x + 40, y=y + 10)
            state["phase"] = "timer_drained"
            return .3
        if phase == "timer_drained":
            from angelo_agent import detail_frame, detail_frame_life, edit_tool_hold
            if not wait(phase, lambda: not edit_tool_hold.running() and not detail_frame._pending
                        and not bpy.app.timers.is_registered(detail_frame_life._retry_pending)):
                return .2
            untimed(state.pop("saved"))
            delivered = summary(state.pop("calls"))
            got, before = height("Deck"), state["measured"]["deck_timer_before"]
            state["measured"]["timer_delivery"], state["measured"]["deck_timer_after"] = delivered, got
            from detail_evidence_support import acknowledged
            checks["the_retry_timer_delivers_a_held_apply_after_a_view_turn"] = delivered["drained_by_a_retry"] and \
                acknowledged(bpy.data.objects["Deck"]) and \
                state["measured"]["timer_pending"] >= 1 and tuple(bpy.data.objects["Deck"].scale) == (1.0, 1.0, 1.0) \
                and got[1] == before[1] and abs(got[0] - before[0]) < 1e-5 * before[0]
            state["phase"] = "origins_start"
            return .5
        if phase in ORIGIN_PHASES:
            return origins_phase(phase)
        if phase == "drag_native":
            return drag_phase("native", "drag_python")
        if phase == "drag_python":
            return drag_phase("python", "dragged")
        if phase == "dragged":
            native, python = state["measured"]["drag_native"], state["measured"]["drag_python"]
            checks["the_drags_moved_the_rubble"] = native["rubble_moved"] and python["rubble_moved"]
            checks["a_native_drag_hands_python_no_update"] = native["updates"] > 0 and \
                native["python_updates_seen"] == 0
            capture("evidence-7-dragged.png")
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
