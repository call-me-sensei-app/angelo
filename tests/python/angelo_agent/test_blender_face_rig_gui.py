# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions by hand in a real window (doc/angelo/face_expressions.rst): the card the chat bar's + menu opens,
driven by synthetic clicks on its own controls in the default Director startup.

On a synthetic head with its eyeballs as objects of their own (``face_rig_heads``), selected with the face:

* the + menu row's operator opens the corner card, which offers Find Landmarks;
* Find Landmarks places a marker per landmark and lists each, saying how it was found;
* a click on a marker's row selects that marker (to move it), and the card follows the face it belongs to;
* a moved marker shows as a doubt with Markers Look Right; pressing it vouches for the markers (v5 break-it M1);
* Make Expressions writes the 52 keys on the face and on each eyeball object and lists the checks, all passed; a marker
  moved after that leaves the landmark check unknown until Markers Look Right; a sculpted key is kept and said, with
  Remake Edited on the card remaking it;
* Add Controls puts the control board beside the face, every key driven;
* Go Live opens the port and the card waits for the phone with this computer's address; packets sent to it on
  loopback, as a phone app sends them, move the board and the card shows them arriving; Record and Stop and Key key
  a take on the board; with no packets the card says the phone went quiet; Stop Live closes the port;
* another app's port already in use is refused on the card by its number;
* the card in Arabic (right to left) and in a narrow 3D view;
* a mesh past the size bound (the bound lowered for the test) is refused on the card with Allow Large Meshes, which
  runs it;
* the close button closes the card, and the 3D view keeps the person's work.

Every card action is also an operator in F3 (the corner card is not modal and takes no keys from the 3D view).

Screenshots of each state are saved for review. Run through ``run_native_suites.py --gui --include
test_blender_face_rig_gui``; ``face-rig-gui.json`` holds ``success`` and ``phase == "complete"``. No provider,
account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

assert not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-face-rig-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import face_rig_heads as heads  # noqa: E402
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402
import qa_input  # noqa: E402
from face_rig_gui_parts import (covered, frames, guessed_first, look, look_back, looked_back,  # noqa: E402
                                mesh_object, narrow, corner_judgement, opening_respects_face_coverage, rows_of, variant_look,
                                clipped, whole)
from angelo_agent import face_rig_spec as spec, product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')  # The default Director startup, as people see it.
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "face-rig-gui.json"
LANGUAGE = os.environ.get("ANGELO_FACE_QA_LANGUAGE", "")   # The suite's variants (native_suite_manifest).
state = {"phase": "boot", "success": False, "checks": {}, "steps": {}, "screenshots": {},
         "fixture": "Default Director startup, a synthetic head with eyeball objects, synthetic window events; no "
                    "provider, account or inference"}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def view():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW'), area.spaces.active


def send(kind, value='NOTHING', x=None, y=None):
    _, region, _ = view()
    window().event_simulate(type=kind, value=value, x=region.x + region.width // 2 if x is None else int(x),
                            y=region.y + region.height // 2 if y is None else int(y))


HELD = {}


def hold_port(port):
    """Another app holding ``port``, then the card's click on it."""
    import socket
    def run():
        HELD[port] = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        HELD[port].bind(("0.0.0.0", port))
        click_card("port", str(port))()
    return run


def release_ports():
    def run():
        for sock in HELD.values():
            sock.close()
        HELD.clear()
        click_card("port", "11111")()
    return run


def fits():
    """Whether every control of the shown card lies inside its 3D view."""
    plan = plan_now()
    _area, region, _space = view()
    return bool(plan) and all(0 <= r[0] and r[0] + r[2] <= region.width + 1 for r, _a, _v in plan.hits)


def plan_now():
    from angelo_agent import card_host
    return card_host._active.plan if card_host._active else None


def redrawn():
    """The card has laid itself out again since the last ``move_marker``."""
    plan = plan_now()
    return plan is not None and plan is not _MOVED.get("plan")


def card():
    from angelo_agent import card_host
    shown = card_host.active_card()
    return shown if shown is not None and shown.kind == "face_expressions" else None


class NeedsScroll(Exception):
    """The control a step clicks is scrolled out of the card's window (the card kit scrolls a card too tall for its
    view, as at 1024 x 700), or the card is still laying itself out: the step runs again on the next tick."""


def settled():
    """The card's layout is the one it had a tick ago (bounded: at most 12 ticks per step). A click sent while the
    card lays itself out again (an ask that grew it, a corner change) is handled against the new layout and misses."""
    plan, tries = plan_now(), state.setdefault("settle", {})
    same = plan is not None and plan is _SEEN.get("plan")
    _SEEN["plan"] = plan
    tries[state["index"]] = tries.get(state["index"], 0) + 1
    return same or tries[state["index"]] > 12


_SEEN = {}


def once(run):
    """``run`` done once for the step it belongs to, however often the step runs again (``NeedsScroll``)."""
    def guarded():
        done = state.setdefault("done", set())
        if state["index"] not in done:
            done.add(state["index"])
            run()
    return guarded


def wheel_toward(action, plan):
    """A wheel turn over the card's scrolling window, down to its end then up, as a person reaches a control."""
    from angelo_agent import card_host
    assert plan is not None and plan.scroll, "no %s on the card" % (action,)
    key, box = next(iter(plan.scroll.items()))
    turns = state.setdefault("turns", {})
    turns[action] = turns.get(action, 0) + 1
    assert turns[action] <= 40, "%s not reached by scrolling" % (action,)
    offset, up = card_host._active.ui.scroll.get(key, 0.0), state.setdefault("up", {}).get(action, False)
    if not up and offset >= box["content"] - box["visible"] - 1:
        up = True
    elif up and offset <= 1:
        up = False
    state["up"][action] = up
    _, region, _ = view()
    x, y = qa_hit.point(qa_hit.CARD, region, box["rect"])
    wheel = [('WHEELUPMOUSE', 'PRESS', (x, y))] if up else [('WHEELDOWNMOUSE', 'PRESS', (x, y))]   # Not a button.
    qa_input.send(window(), [('MOUSEMOVE', 'NOTHING', (x, y))] + wheel)
    state["scrolled"] = True
    raise NeedsScroll(action)


def click_card(action, value=None):
    """A click on the shown card's control for (action, value), at its centre in window pixels; scrolled to first
    when the card scrolls and it is out of the card's window."""
    def run():
        if not settled():
            raise NeedsScroll(action)
        plan = plan_now()
        rect = next((r for r, a, v in plan.hits if a == action and (value is None or v == value)), None)
        if rect is None or clipped(rect, plan):   # Off, or partly out of, the card's scrolling window: as a person,
            wheel_toward(action, plan)            # scroll it into view first (its centre may be outside the card).
        state.setdefault("pressed", {})[action] = {"rect": rect, "card": plan.card, "whole": whole(rect, plan)}
        assert whole(rect, plan), "%s is not whole on the card: %s in %s" % (action, rect, plan.card)
        _, region, _ = view()
        x, y = qa_hit.point(qa_hit.CARD, region, rect)   # Mirrored about itself in Arabic (the card kit's rule).
        qa_input.send(window(), [('MOUSEMOVE', 'NOTHING', (x, y)), ('LEFTMOUSE', 'PRESS', (x, y)),
                                 ('LEFTMOUSE', 'RELEASE', (x, y))])
    return run


def scene_fixture():
    """The face and its two eyeball objects, in front of the camera, selected with the face active."""
    pts, tris, _truth, parts = heads.head(rings=72, segments=96)
    eye = np.concatenate([parts["EYE_L"], parts["EYE_R"]])
    keep = np.setdiff1d(np.arange(len(pts)), eye)
    remap = -np.ones(len(pts), int)
    remap[keep] = np.arange(len(keep))
    place = Matrix.Translation((0.0, 0.0, 1.0)) @ Matrix.Scale(4.0, 4)
    face = mesh_object("Face", pts[keep], remap[tris[np.all(np.isin(tris, keep), axis=1)]], place)
    eyes = []
    for tag in ("EYE_L", "EYE_R"):
        index = parts[tag]
        local = -np.ones(len(pts), int)
        local[index] = np.arange(len(index))
        eyes.append(mesh_object("Eye." + tag[-1], pts[index], local[tris[np.all(np.isin(tris, index), axis=1)]], place))
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in (face, *eyes))
    bpy.context.view_layer.objects.active = face
    area, region, space = view()
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.view3d.view_axis(type='FRONT')
        bpy.ops.view3d.view_selected()


def open_card():
    """What the chat bar's + menu row runs (``chat_destinations`` Feature ``face_expressions``): its operator."""
    area, region, _ = view()
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.angelo.face_card('EXEC_DEFAULT')


def snapshot():
    from angelo_agent import face_rig_blender as fb, face_rig_controls as fc, face_rig_live as live
    face = bpy.data.objects.get("Face")
    shown = card()
    plan = plan_now() if shown else None
    key = face.data.shape_keys if face else None
    record = json.loads(key["angelo_face_checks"]) if key is not None and key.get("angelo_face_checks") else None
    board = key.get(fc.LINK) if key is not None else None
    receiver = live.receiver()
    status = receiver.status() if receiver is not None else None
    if status is None:
        live_state = "off"
    elif status["packets"] == 0:
        live_state = "waiting"
    elif status["since"] is not None and status["since"] > 1.5:
        live_state = "quiet"
    else:
        live_state = "receiving"
    return {"card": shown is not None,
            # Every control the card has, in its window or scrolled out of it (each is in its focus order).
            "actions": sorted({a for _r, a, _v in plan.hits} | {a for a, _v in getattr(plan, "focus_order", ())})
            if plan else [],
            "rows": sorted(rows_of(plan)),
            "markers": len(fb.markers(face, bpy.context.scene)) if face else 0,
            "keys": len([k for k in key.key_blocks if k.name in spec.SHAPES]) if key is not None else 0,
            "eye_keys": [len(o.data.shape_keys.key_blocks) if o.data.shape_keys else 0
                         for o in (bpy.data.objects.get("Eye.L"), bpy.data.objects.get("Eye.R"))],
            "checks": {c["name"]: c["passed"] for c in record["checks"]} if record else {},
            "board": board is not None,
            "drivers": len(key.animation_data.drivers) if key is not None and key.animation_data else 0,
            "active": bpy.context.view_layer.objects.active.name if bpy.context.view_layer.objects.active else None,
            "live": live_state, "recording": bool(status and status["recording"]),
            "recorded": status["recorded"] if status else 0, "live_error": live.error(),
            "board_jaw": round(float(board.get("jawOpen", -1.0)), 3) if board is not None else None,
            "board_keyed": bool(board is not None and board.animation_data and board.animation_data.action),
            "scale": bpy.context.preferences.view.ui_scale, "fits": fits() if shown else None,
            "language": bpy.context.preferences.view.language,
            "row_order": rows_of(plan),
            "statuses": {n: e.get(fb.STATUS, "") for n, e in fb.markers(face, bpy.context.scene).items()} if face else {},
            "made_moved": bool(shown and record and shown._moved(face, record)),
            "person_moved": bool(shown and face and shown._person_moved(face)),
            "clipboard": bpy.context.window_manager.clipboard,
            "confirmed": bool(face and "confirmed" in json.loads(face.get(fb.STATUS) or "{}")),
            "edited": (record or {}).get("edited", []), "error": shown.error if shown else "",
            "folded": bool(shown and shown.shown_folded), "covered": covered(shown, plan),
            "corner_judgement": corner_judgement(shown, plan),
            "peeks": plan is not None and plan.peek is not None}


_MOVED = {}


def move_marker(name, then=None):
    """The person drags a marker a little (as G in the 3D view would), then optionally clicks the card."""
    @once
    def move():
        from angelo_agent import face_rig_blender as fb
        _MOVED["plan"] = plan_now()   # The card redraws for the move (and may change corner): ``redrawn``.
        empty = fb.markers(bpy.data.objects["Face"], bpy.context.scene)[name]
        empty.location.z += 0.004

    def run():
        move()
        if then is not None:
            then()
    return run


def sculpt(name, then=None):
    """The person sculpts one of the expression keys a little, then optionally clicks the card."""
    @once
    def edit():
        face = bpy.data.objects["Face"]
        block = face.data.shape_keys.key_blocks[name]
        co = np.empty(len(block.data) * 3, np.float32)
        block.data.foreach_get("co", co)
        co[2::3] += 0.001
        block.data.foreach_set("co", co)
        face.data.update()

    def run():
        edit()
        if then is not None:
            then()
    return run


def start_live_elsewhere():
    """Live started outside the card (F3's Live Face Capture, Start), the card already open and folded."""
    from angelo_agent import face_rig_live as live
    live.start([bpy.data.objects["Face"], bpy.data.objects["Eye.L"], bpy.data.objects["Eye.R"]], 11111)


BOUND = spec.MAX_VERTICES


def bound(limit, then=None):
    """The size bound lowered below this face (instead of a 300,000-vertex fixture), then optionally a click."""
    def run():
        spec.MAX_VERTICES = limit
        if then is not None:
            then()
    return run


STEPS = (
    # It acts on the face, with the corner, peek and fold rules checked as it opens (CK-1).
    ("plus_menu_opens_the_card", open_card,
     lambda b, a: opening_respects_face_coverage(a) and ("find" in a["actions"] or a["folded"]), "face-card.png", 4.0),
    ("the_chevron_folds_it", lambda: None if card() and card().fold.folded else click_card("collapse")(),
     lambda b, a: a["folded"] and "expand" in a["actions"] and "find" not in a["actions"], "face-folded.png", 3.0),
    ("the_title_row_opens_it", click_card("expand"), lambda b, a: not a["folded"] and "find" in a["actions"],
     None, 3.0),
    ("find_places_markers", click_card("find"),
     lambda b, a: a["markers"] >= len(spec.REQUIRED) and set(spec.REQUIRED) <= set(a["rows"]) and guessed_first(a),
     "face-markers.png", 8.0),
    ("a_row_selects_its_marker", click_card("select", "EYE_L"),
     lambda b, a: a["active"] is not None and a["active"] != "Face" and a["card"] and "make" in a["actions"],
     "face-marker-selected.png", 4.0),
    # Moved, then clicked once the card has redrawn: a click in the move's own tick can land where the card was.
    ("a_marker_moved", move_marker("NOSE_TIP"), lambda b, a: a["person_moved"] and redrawn(), None, 3.0),
    ("find_again_asks_after_a_move", click_card("find"),
     lambda b, a: a["person_moved"] and "find_confirmed" in a["actions"] and "find_cancel" in a["actions"],
     "face-find-confirm.png", 4.0),
    ("cancel_keeps_the_moved_marker", click_card("find_cancel"),
     lambda b, a: a["person_moved"] and "make" in a["actions"] and "find_confirmed" not in a["actions"]
     and "confirm" in a["actions"], "face-doubts.png", 4.0),
    # The moved marker is unchecked until the person vouches (v5 break-it review, M1).
    ("markers_look_right_vouches", click_card("confirm"),
     lambda b, a: a["confirmed"] and "confirm" not in a["actions"] and "make" in a["actions"], None, 4.0),
    ("make_writes_the_keys", click_card("make"),
     lambda b, a: a["keys"] == 52 and all(n >= 53 for n in a["eye_keys"]) and a["checks"] and all(a["checks"].values())
     and "controls" in a["actions"] and "make" in a["actions"], "face-made.png", 10.0),
    ("a_moved_marker_offers_make_again", move_marker("NOSE_TIP"),
     lambda b, a: a["made_moved"] and "make" in a["actions"], "face-made-moved.png", 4.0),
    ("make_again_follows_the_marker", click_card("make"),
     lambda b, a: not a["made_moved"] and a["keys"] == 52 and a["checks"].get("landmarks_trusted") is not True
     and "confirm" in a["actions"], "face-made-doubts.png", 10.0),
    ("confirming_trusts_the_made_keys", click_card("confirm"),
     lambda b, a: a["checks"].get("landmarks_trusted") is True and "confirm" not in a["actions"], None, 4.0),
    ("a_sculpted_key_is_kept_and_said", sculpt("eyeBlinkLeft", click_card("make")),
     lambda b, a: "eyeBlinkLeft" in a["edited"] and "replace_edited" in a["actions"], "face-edited.png", 10.0),
    ("replace_edited_replaces_it", click_card("replace_edited"),
     lambda b, a: not a["edited"] and "replace_edited" not in a["actions"] and a["keys"] == 52, None, 10.0),
    ("add_controls_drives_them", click_card("controls"),
     lambda b, a: a["board"] and a["drivers"] == 52, "face-board.png", 8.0),
    ("go_live_waits_for_the_phone", click_card("live"),
     lambda b, a: a["live"] == "waiting" and "record" not in a["actions"] and "copy" in a["actions"],
     "face-live-waiting.png", 4.0),
    ("copy_puts_the_target_on_the_clipboard", click_card("copy"), lambda b, a: ":11111" in (a["clipboard"] or ""),
     None, 3.0),
    ("frames_move_the_board", frames(b"jawOpen-50|mouthSmile_L-100|eyeBlink_R-30"),
     lambda b, a: a["live"] == "receiving" and a["board_jaw"] == 0.5, "face-live-receiving.png", 4.0),
    ("record_starts", click_card("record"), lambda b, a: a["recording"], None, 4.0),
    ("recording_counts", frames(*[("jawOpen-%d|eyeBlink_L-100" % (k * 5)).encode() for k in range(21)], pause=0.03),
     lambda b, a: a["recording"] and a["recorded"] >= 15, "face-live-recording.png", 4.0),
    ("stop_and_key_keys_the_board", click_card("record"), lambda b, a: not a["recording"] and a["board_keyed"],
     "face-live-keyed.png", 4.0),
    # Wall-clock time: the card calls the phone quiet 1.5 s after its last frame (face_rig_card.QUIET_AFTER), and
    # this step waits up to 4 s for it: a 2.5 s margin, polled, so only a stalled machine could miss it.
    ("the_phone_goes_quiet", lambda: None, lambda b, a: a["live"] == "quiet", "face-live-quiet.png", 4.0),
    ("stop_live_closes_the_port", click_card("live_stop"), lambda b, a: a["live"] == "off", "face-live-off.png", 4.0),
    # Folded, then Live started as F3's Start does it: the card never hides an open port (v11 break-it, SHOULD-3).
    ("folded_first", lambda: None if card().fold.folded else click_card("collapse")(), lambda b, a: a["folded"],
     None, 3.0),
    ("live_from_f3_opens_the_card", start_live_elsewhere,
     lambda b, a: a["live"] == "waiting" and not a["folded"] and "live_stop" in a["actions"]
     and "collapse" not in a["actions"], "face-live-unfolded.png", 4.0),
    # Stopped, the person's own fold comes back (drawn folded again).
    ("stopped_again", click_card("live_stop"), lambda b, a: a["live"] == "off" and a["folded"] and "expand" in a["actions"],
     "face-folded-again.png", 4.0),
    ("opened_again", click_card("expand"),   # Pressed whole (click_card asserts it), the folded card opens.
     lambda b, a: not a["folded"] and "make" in a["actions"], "face-opened-again.png", 3.0),
    ("pick_a_busy_port", hold_port(49983), lambda b, a: a["live"] == "off", None, 3.0),
    ("a_busy_port_is_refused", click_card("live"), lambda b, a: a["live"] == "off" and "49983" in a["live_error"],
     "face-live-busy.png", 4.0),
    ("back_to_live_link_face", release_ports(), lambda b, a: True, None, 1.0),
    ("arabic_right_to_left", look(language="ar_EG"), lambda b, a: a["card"] and a["language"] == "ar_EG", "face-card-ar.png",
     3.0),
    ("the_run_language_again", look_back(), lambda b, a: a["language"] == looked_back("language"), None, 2.0),
    ("a_narrow_view", narrow(True), lambda b, a: a["card"] and a["scale"] == 4.0 and a["fits"],
     "face-card-narrow.png", 3.0),
    ("wide_again", narrow(False), lambda b, a: a["scale"] == looked_back("ui_scale") and a["fits"], None, 3.0),
    ("a_large_mesh_offers_run_anyway", bound(1000, click_card("make")),
     lambda b, a: bool(a["error"]) and "allow_large" in a["actions"], "face-large.png", 6.0),
    ("run_anyway_runs_it", click_card("allow_large"),
     lambda b, a: not a["error"] and "allow_large" not in a["actions"] and a["keys"] == 52, None, 10.0),
    ("the_bound_back", bound(BOUND), lambda b, a: True, None, 1.0),
    ("card_closes", click_card("close"), lambda b, a: not a["card"] and a["keys"] == 52, "face-closed.png", 4.0),
)


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"][name] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state["phase"] = "complete"
        state["success"] = all(state["checks"].values()) and all(s["passed"] is not False
                                                                 for s in state["steps"].values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_FACE_RIG_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 300, "face card fixture timed out in " + state["phase"]
        from angelo_agent import director
        if state["phase"] == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            send('MOUSEMOVE')
            state["phase"], state["settled"] = "settle", time.monotonic()
            return .2
        if state["phase"] == "settle":
            if time.monotonic() - state["settled"] < 1.5:
                return .2
            scene_fixture()
            if LANGUAGE:   # A variant's language (German, Arabic) from the start: every capture in it.
                variant_look(LANGUAGE)
            state["checks"]["menu_rows_registered"] = all(
                __import__("angelo_agent.chat_destinations", fromlist=["x"]).feature(f)
                for f in ("face_expressions", "face_controls", "face_capture"))
            capture("face-start.png")
            state["phase"], state["index"], state["pending"] = "step", 0, None
            save()
            return .3
        if state["phase"] == "step":
            if state["pending"]:
                name, test, shot, before, sent, wait = state["pending"]
                after = snapshot()
                passed = bool(test(before, after))
                if not passed and time.monotonic() - sent < wait:
                    return .1  # A card click takes a few event-loop passes.
                state["steps"][name] = {"passed": passed, "before": before, "after": after}
                state["pending"] = None
                state["index"] += 1
                if shot:
                    capture(shot)
                save()
            if state["index"] >= len(STEPS):
                finish()
                return None
            name, run, test, shot, wait = STEPS[state["index"]]
            before = state.setdefault("before", {}).setdefault(state["index"], snapshot())   # Before its first try.
            try:
                run()
            except NeedsScroll:
                return .15   # Wheeled toward the control: try again once the card has redrawn.
            state["pending"] = (name, test, shot, before, time.monotonic(), wait)
            return .3
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
