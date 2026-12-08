# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit card's Pieces page in the running app: fasteners, a grille and cloth added by clicks, with Undo and
New Seed, and what dense pieces cost the viewport.

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. Checked against doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth" and "The card": F3's
Fasteners, Grilles and Cloth (the operator's invoke) opens the card on its Pieces page for the active mesh; Bolts
chosen by a click and Add Fasteners puts one Angelo Fasteners modifier on a crate (heads as estimated, the agent's
checks passing, the crate's geometry unchanged) and the 3D view shows them; one Ctrl+Z takes it away; Grille with
Vent Slots on a vent plate; Cloth with Diamonds on a seat's top faces, then New Seed reshuffling it. Last, the
redraw time of the 3D view with each kind near its limit on a plate of its own, against the same view without it.

Run through ``run_native_suites.py --gui --include test_blender_detail_pieces_card``; check
``detail-pieces-card.json`` for ``success`` and ``phase == "complete"``. The screenshots are the GUI proof.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import statistics
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402  (window pixels of a surface's points: scale and right to left)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-pieces-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "detail-pieces-card.json"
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


def card_point(action, value=None):
    """Where the card draws that control now, or None when it draws none (no card yet, no plan drawn yet, or no such
    control in the plan). Any other failure (coordinates, the host's invariants) raises and fails the suite."""
    from angelo_agent import card_host
    active = card_host._active
    if active is None:   # No card host open yet.
        return None
    plan = active.plan   # Read directly: a broken host fails the suite, never reads as "not drawn yet".
    if plan is None:
        return None
    area = next((a for a in window().screen.areas if a.session_uid == active.area), None)
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area is not None else None
    if region is None:
        return None
    for rect, name, found in reversed(plan.hits):
        if name == action and (value is None or found == value):
            return qa_hit.point(qa_hit.CARD, region, rect)   # Mirrored about the card's own axis in RTL.
    return None


def card_hit(action, value=None):
    point = card_point(action, value)
    if point is None:
        raise AssertionError("No %s %s on the card" % (action, value))
    return point


def shown(action, value=None):
    """Whether the card shows that control now (a page or choice change appears only after the card's redraw, which
    a loaded machine can take longer to reach than a fixed pause)."""
    return card_point(action, value) is not None


KIND_CONTROL = {"FASTENERS": "head", "GRILLE": "grille", "CLOTH": "cloth"}   # A control only that kind's layout has.


def drawn_button(message):
    """Whether the plan on screen draws a button labelled ``message`` (translated as the card draws it), enabled or
    not: a disabled button has no hit target but is still drawn."""
    from angelo_agent import card_host
    from angelo_agent.ui_text import iface_
    label = iface_(message)
    return any(op[0] == "button" and op[2] == label for op in card_host._active.plan.ops)


def current():
    """Whether the plan on screen was laid out for the card as it is now (the host keys each plan by the card's
    version, card_host's plan_key)."""
    from angelo_agent import card_host
    active = card_host._active
    return active is not None and active.plan is not None and active.plan_key is not None and \
        active.plan_key[10] == card().version()


def drawn_for(**chosen):
    """Whether the card holds these choices and has drawn the layout for them: a control shared by two layouts (Top
    Faces), or moved by a choice, is only clicked where the current plan draws it."""
    held = card().state
    return all(held.get(key) == value for key, value in chosen.items()) and current() and \
        shown(KIND_CONTROL[held["piece_kind"]])


def card():
    from angelo_agent import card_host
    return card_host.active_card()


def card_ready():
    from angelo_agent import card_host
    return card_host.is_active("detail_kit") and card_host._active.plan is not None


def geometry(obj):
    from angelo_agent import detail_system
    return detail_system.mesh_digest(obj.data)


def _undo():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    x, y = area.x + area.width // 2, area.y + area.height // 2
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type='Z', value=value, ctrl=True, x=x, y=y)


def build_scene():
    """A crate, a vent plate and a seat, none of them a shape the pieces were written on."""
    for obj in list(bpy.context.scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    shapes = {}
    for name, location, scale in (("Crate", (-2.6, 0.0, 0.45), (1.8, 1.1, 0.9)), ("Vent", (0.0, 0.0, 0.6), None),
                                  ("Seat", (2.6, 0.0, 0.2), (1.3, 1.3, 0.4))):
        if name == "Vent":
            bpy.ops.mesh.primitive_plane_add(size=1.4, location=location, rotation=(1.2, 0.0, 0.3))
        else:
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=location)
            bpy.context.active_object.scale = scale
        bpy.context.active_object.name = name
        shapes[name] = bpy.context.active_object
    activate("Crate")
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo_push(message="Pieces QA scene")
    return shapes


def activate(name):
    bpy.ops.object.select_all(action='DESELECT')
    obj = bpy.data.objects[name]
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DETAIL_PIECES_CARD", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def receipt(obj):
    return json.loads(obj.modifiers[-1].node_group["angelo_detail_receipt"]) if obj.modifiers else {}


def good(got, kind):
    return got.get("kind") == kind and got.get("pieces", 0) > 0 and \
        all(check["passed"] for check in got.get("checks", [])) and bool(got.get("checks"))


def frame(name):
    """The 3D view framed on ``name``, as a person zooms to what they work on (the screenshots show the detail)."""
    activate(name)
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.view3d.view_selected()


def open_pieces(name):
    frame(name)
    with bpy.context.temp_override(window=window()):
        bpy.ops.angelo.detail_pieces('INVOKE_DEFAULT')   # F3's Fasteners, Grilles and Cloth: the card's invoke.


def redraw_ms(trials=7):
    """The 3D view's redraw time, median of ``trials`` (ten redraws each, with the buffer swap)."""
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    samples = []
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        for _trial in range(trials):
            start = time.perf_counter()
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=10)
            samples.append((time.perf_counter() - start) * 100.0)
    return round(statistics.median(samples), 2)


def viewport_cost():
    """Each kind near its limit on a plate of its own, framed, against the same framed plate without it."""
    from angelo_agent import detail_pieces_ui, detail_pieces_system
    rows = {}
    dense = {"FASTENERS": ({"kind": "FASTENERS", "layout": "CORNERS", "size": 0.005, "margin": 0.006}, 70),
             "GRILLE": ({"kind": "GRILLE", "cell_size": 0.0116}, 1),
             "CLOTH": ({"kind": "CLOTH", "cell_size": 0.0202}, 1)}
    for obj in list(bpy.context.scene.objects):
        obj.hide_set(True)
    for kind, (params, cuts) in dense.items():
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=cuts, y_subdivisions=cuts, size=2.0, location=(0, 0, 8))
        plate = bpy.context.active_object
        area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(window=window(), area=area, region=region):
            bpy.ops.view3d.view_selected()
        bare = redraw_ms()
        made = detail_pieces_ui.apply_pieces(bpy.context, plate, params)
        facts = detail_pieces_system.piece_facts(plate, bpy.context.evaluated_depsgraph_get())
        rows[kind] = {"pieces": made["pieces"], "faces": facts["faces"], "bare_ms": bare, "with_ms": redraw_ms()}
        capture("pieces-dense-%s.png" % kind.lower())
        bpy.data.objects.remove(plate)
    state["measured"]["viewport_redraw_ms"] = rows
    state["measured"]["gpu"] = bpy.context.preferences.system.gpu_backend if hasattr(
        bpy.context.preferences.system, "gpu_backend") else None
    checks["dense_pieces_draw"] = all(row["pieces"] > 0 and row["with_ms"] > 0 for row in rows.values())


def tick():
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            from angelo_agent import director
            if not (qa_boot.started() and director.is_director(window())):   # The default view: Director.
                return .3
            shapes = build_scene()
            state["geometry"] = {name: geometry(obj) for name, obj in shapes.items()}
            frame("Crate")
            state["before"] = str(capture("pieces-0-scene.png"))
            open_pieces("Crate")
            state["phase"] = "fasteners"
            return .6
        if phase == "fasteners":
            if not wait(phase, card_ready):
                return .2
            checks["the_invoke_opens_the_pieces_page"] = card().page == "pieces" and card().mesh == "Crate"
            if not wait(phase, lambda: shown("head", "BOLT")):   # The card shows it after its redraw.
                return .2
            press(*card_hit("head", "BOLT"))
            state["phase"] = "add_fasteners"
            return .4
        if phase == "add_fasteners":
            if not wait(phase, lambda: drawn_for(head="BOLT") and shown("apply", "pieces")):   # Then one screenshot.
                return .2
            checks["a_click_chooses_bolts"] = card().state["head"] == "BOLT"
            capture("pieces-1-fasteners-card.png")
            press(*card_hit("apply", "pieces"))
            state["phase"] = "fasteners_done"
            return .6
        if phase == "fasteners_done":
            if not wait(phase, lambda: (card().result is not None or card().error) and current() and shown("close")):
                return .2
            crate = bpy.data.objects["Crate"]
            got = receipt(crate)
            state["measured"]["fasteners"] = {k: got.get(k) for k in ("pieces", "estimate", "sizes", "build_ms")}
            checks["add_fasteners_puts_bolts_on_the_crate"] = not card().error and len(crate.modifiers) == 1 and \
                good(got, "FASTENERS") and got["sizes"]["head"] == "BOLT" and got["pieces"] == got["estimate"]
            checks["the_crates_geometry_is_unchanged"] = geometry(crate) == state["geometry"]["Crate"]
            shot = capture("pieces-2-fasteners.png")
            state["measured"]["fasteners_view_changed"] = round(changed(Path(state["before"]), shot), 4)
            checks["the_view_shows_the_fasteners"] = state["measured"]["fasteners_view_changed"] > 0.001
            press(*card_hit("close"))
            state["phase"] = "undo"
            return .5
        if phase == "undo":
            _undo()
            state["phase"] = "undone"
            return 1.0
        if phase == "undone":
            crate = bpy.data.objects["Crate"]
            checks["one_undo_removes_the_fasteners"] = not crate.modifiers and \
                geometry(crate) == state["geometry"]["Crate"]
            open_pieces("Vent")
            state["phase"] = "grille"
            return .5
        if phase == "grille":
            if not wait(phase, card_ready):
                return .2
            if not wait(phase, lambda: shown("piece_kind", "GRILLE")):   # The card shows it after its redraw.
                return .2
            press(*card_hit("piece_kind", "GRILLE"))
            state["phase"] = "slots"
            return .4
        if phase == "slots":
            if not wait(phase, lambda: drawn_for(piece_kind="GRILLE") and shown("grille", "slots")):
                return .2
            press(*card_hit("grille", "slots"))
            state["phase"] = "add_grille"
            return .4
        if phase == "add_grille":
            if not wait(phase, lambda: drawn_for(piece_kind="GRILLE", grille="slots") and shown("apply", "pieces")):
                return .2
            capture("pieces-3-grille-card.png")
            press(*card_hit("apply", "pieces"))
            state["phase"] = "grille_done"
            return .6
        if phase == "grille_done":
            if not wait(phase, lambda: (card().result is not None or card().error) and current() and shown("close")):
                return .2
            got = receipt(bpy.data.objects["Vent"])
            state["measured"]["grille"] = {k: got.get(k) for k in ("pieces", "estimate", "sizes", "build_ms")}
            checks["add_grille_cuts_vent_slots"] = not card().error and good(got, "GRILLE") and \
                got["sizes"]["grille_pattern"] == "SLOT"
            from angelo_agent import detail_card
            checks["a_grille_offers_no_new_seed"] = card().made is None and not shown("reseed") and \
                not drawn_button(detail_card.NEW_SEED)   # Neither a target nor a drawn (disabled) button.
            capture("pieces-4-grille.png")
            press(*card_hit("close"))
            state["phase"] = "cloth_open"
            return .5
        if phase == "cloth_open":
            open_pieces("Seat")
            state["phase"] = "cloth"
            return .5
        if phase == "cloth":
            if not wait(phase, card_ready):
                return .2
            if not wait(phase, lambda: shown("piece_kind", "CLOTH")):   # The card shows it after its redraw.
                return .2
            press(*card_hit("piece_kind", "CLOTH"))
            state["phase"] = "cloth_top"
            return .4
        if phase == "cloth_top":
            if not wait(phase, lambda: drawn_for(piece_kind="CLOTH") and shown("faces", "FACING")):
                return .2
            press(*card_hit("faces", "FACING"))
            state["phase"] = "diamonds"
            return .4
        if phase == "diamonds":
            if not wait(phase, lambda: drawn_for(piece_kind="CLOTH", faces="FACING") and shown("cloth", "DIAMONDS")):
                return .2
            press(*card_hit("cloth", "DIAMONDS"))
            state["phase"] = "add_cloth"
            return .4
        if phase == "add_cloth":
            if not wait(phase, lambda: drawn_for(piece_kind="CLOTH", faces="FACING", cloth="DIAMONDS")
                        and shown("apply", "pieces")):
                return .2
            capture("pieces-5-cloth-card.png")
            press(*card_hit("apply", "pieces"))
            state["phase"] = "cloth_done"
            return .6
        if phase == "cloth_done":
            if not wait(phase, lambda: card().error or (card().result is not None and current() and shown("reseed"))):
                return .2
            if card().error:   # A refusal is reported as itself, never as a timeout.
                raise AssertionError("Add Cloth was refused: %s" % card().error)
            seat = bpy.data.objects["Seat"]
            got = receipt(seat)
            state["measured"]["cloth"] = {k: got.get(k) for k in ("pieces", "estimate", "sizes", "chosen_faces")}
            checks["add_cloth_quilts_the_seats_top"] = not card().error and good(got, "CLOTH") and \
                got["sizes"]["cloth_pattern"] == "DIAMONDS" and got["chosen_faces"] == 1
            state["cloth_shot"] = str(capture("pieces-6-cloth.png"))
            state["reseed_from"] = card().version()
            press(*card_hit("reseed"))
            state["phase"] = "reseeded"
            return .8
        if phase == "reseeded":   # The card after New Seed: a newer version, its plan drawn.
            if not wait(phase, lambda: card().version() != state["reseed_from"] and current() and shown("close")):
                return .2
            seat = bpy.data.objects["Seat"]
            got = receipt(seat)
            shot = capture("pieces-7-cloth-new-seed.png")
            state["measured"]["new_seed_view_changed"] = round(changed(Path(state["cloth_shot"]), shot), 4)
            checks["new_seed_reshuffles_the_cloth"] = got.get("seed") == 1 and \
                state["measured"]["new_seed_view_changed"] > 0.0005
            press(*card_hit("close"))
            state["phase"] = "cost"
            return .5
        if phase == "cost":
            if not wait(phase, lambda: card() is None):   # The result card closed before the view is measured.
                return .2
            viewport_cost()
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
